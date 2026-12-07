# Progress

每个 milestone 完成时追加一条：做了什么、验收结果、遗留问题。

## 待决

- **默认 data 目录是否重置（M2 遗留）**：推荐默认：不重置，保留已有数据，不做覆盖。（已按默认处理）
- **温故 / 意外是否预留预算（M2 遗留）**：推荐默认：预留。tiering 新增 `lane_budget_reserve`（默认 refresher 15 分钟、serendipity 10 分钟）；该栏没有合格候选时释放回总预算，must_read 不能占用（ADR 0007）。（已按默认处理）
- **真实 DeepSeek 下的 profile 提案质量（M4 遗留）**：推荐默认：暂不验证，等用户积累真实反馈后由用户在 UI 中触发。（已按默认处理）
- **Web"生成修改提案"没有费用确认（M4 遗留）**：推荐默认：保持（单次约几美分），在按钮旁显示"将调用 strong 模型"提示（M5 已加，"精读"按钮同样提示）。（已按默认处理）
- **超长视频字幕被截断（M5 遗留）**：推荐默认：视频单独使用 `fetch.transcript_max_chars`（默认 40 万字符），由 map-reduce 处理。（已按默认处理，M6 已实现）

## 已处理（原待决）

- **`needs_scraper` 信源的页面抓取支持**：原 6 个信源没有可用 RSS，放入 roadmap Backlog。2026-11-04：LMSYS、Anthropic news 与 Anthropic engineering 已通过新的 `type: sitemap` 接入（ADR 0012）；engineering 文章已迁到 `/research/` 下，信源改名为 `anthropic-research`，混入的研究文章由 L1 过滤。Hazy Research、Meta AI（均无 sitemap）、DeepSeek 仍在 Backlog。
- **发布时间异常的条目（M5 遗留）**：早于 1990 年、晚于当前 + 1 天（如 0001-01-01）的发布时间按未知处理；回补信源中时间未知且正文短于 `fetch.backfill_min_content_chars`（2000）的条目视为非文章页，不入库（M6 已实现）。默认 data 中已入库的 item 271（lilian-weng "FAQ"）：用户同意删除，已删除（删前备份 `data/brain.db.bak-before-del271`）。该 feed 每次都包含这一页，但会被上述非文章页规则拦截：临时目录实测新增 52 条，FAQ 被跳过。
- **"GPU 性能与 kernel"的掌握度**：用户确认为"接触过"，已更新 `data/profile.md`。
- **定时任务**：用户同意，已安装每日本地 07:00 运行（EST 下为 UTC 12:00，非高峰时段）。
- **SSH 推送**：用户终端中 SSH 正常，只是 agent 的 shell 无法使用 key；合并改走 `gh` + HTTPS。

## M0 — 仓库与骨架（2026-11-04）

**做了什么**
- 初始化仓库（main）与 remote `git@github.com:chai-yinfeng/2ndBrain.git`，`.gitignore`。
- `pyproject.toml`（uv，src 布局，包 `secondbrain`，入口 `sb`）与 `uv.lock`；依赖 typer、httpx、pyyaml、pydantic，dev 组 pytest、ruff；pytest 注册 `live` marker 并默认跳过。
- `src/secondbrain/config.py`：项目根 / `config/` / `data/` 定位（`SB_DATA_DIR` 可覆盖）、手写 `.env` 解析（不覆盖已有环境变量）、settings 读取（正式文件不存在时退回 example）、LLM 后端解析。
- `src/secondbrain/cli.py`：`sb --help`、`sb doctor`。
- `config/settings.example.yaml`、`sources.example.yaml`、`profile.example.md`，`.env.example`。
- 文档：`CLAUDE.md`、`README.md`、`docs/design.md`、`docs/roadmap.md`、本文件、ADR 0001 / 0002。

**验收结果**
- `uv sync`、`uv run sb --help`、`uv run sb doctor`（未设置 key 时警告、返回 0）、`uv run pytest -q`、`uv run ruff check .` 均通过；首个提交已推送到 `origin/main`。

**遗留问题**
- `DEEPSEEK_API_KEY` 待用户在 `.env` 中填写（M2 真实调用前需要）。
- 价格表为 2026-11 记录的 DeepSeek 官方价，后续变动需手动更新 `config/settings*.yaml`。

## M0 补充 — 回炉机制、时间预算与信源种子（2026-11-04，分支 `m0-roadmap-refresher`）

**做了什么**（纯文档 + 配置，无功能代码）
- 新增 ADR 0003（掌握度 `陌生 / 接触过 / 想回炉 / 扎实`、L1 `content_type` / `refresher_value`、独立温故栏、L2 `prerequisites[]`、M6 SM-2 简化复习）与 ADR 0004（L2 `est_minutes`、每日时间预算为主约束、深读标记与顺延、积压降级、`backfill` 经典回补）。
- `docs/roadmap.md`：M1–M6 按上述机制增补条目与验收；M1 信源 schema 增加 `role`、`backfill`、`needs_scraper`，写入种子清单。
- `docs/design.md`：数据流图加入 lanes（含 refresher）、时间预算、补课池与 wiki 到期复习回路；数据模型增加相应字段。
- `config/settings.example.yaml`：新增 `daily_budget_minutes: 105`、`lanes`（must_read 3 / worth_it 10 / refresher 2 / serendipity 1）、`deep_read_ratio: 0.6`、`backlog_max_days: 3`；原 `tiers` 与 `serendipity_slots` 合并进 `lanes`。
- `config/sources.example.yaml`：完整种子清单（46 个，其中 41 个启用；5 个标 `needs_scraper`；视频源 `enabled: false` 待 M5）。
- `config/profile.example.md`：改为通用模板（背景、领域掌握度表、不想看的内容、内容偏好、时间预算）。
- 个人 profile 只写在本地 `data/profile.md`（gitignore，不提交）。

**验收结果**
- `uv run pytest -q`、`uv run ruff check .` 通过；`git check-ignore data/profile.md` 确认个人 profile 被忽略。

**遗留问题**
- 种子清单中大量 URL 标 `# TODO verify`，部分 YouTube `channel_id` 为占位符 `TODO`，由 M1 / M5 实测确认。
- 本地个人 profile 中有一项掌握度标注为待确认，需用户在 `data/profile.md` 中确认。

## M1 — 采集层（2026-11-04，分支 `m1-ingest`）

**做了什么**
- 新增依赖：feedparser（RSS/Atom 与 arXiv Atom 解析）、trafilatura（网页正文提取）、pypdf（PDF 文本）。
- `models.py`：`SourceConfig`（含 `role`、`backfill`、`needs_scraper`，未知字段报错）、`FetchSettings`、`RawEntry`。
- `config.py`：`sources.yaml` 不存在时退回 `sources.example.yaml`；信源校验（id 唯一、arxiv 需 query、其余需 url）；`fetch` 设置段。
- `net.py`：`HttpClient`（礼貌 UA、超时、429/5xx 与网络错误指数退避重试、按 host 限速、过大响应拒绝）。
- `sources/`：`rss.py`、`arxiv.py`（官方 API，去版本号）、`hf_papers.py`（JSON API，URL 统一为 arXiv abs 页以跨信源去重）。
- `extract/`：`html.py`（trafilatura）、`pdf.py`（前 `pdf_max_pages` 页）。arXiv 先取 HTML 版再退回 PDF；普通条目 feed 正文足够长就直接用，否则抓原网页。
- `urls.py`：URL 规范化 + `content_hash`；`db.py`：`sources`、`items` 两表，`PRAGMA user_version` 迁移。
- `ingest.py`：信源间线程池并发抓取，单信源失败隔离；只有主线程写库。
- CLI：`sb sources list`、`sb fetch [--source ID] [--limit N]`、`sb items list [--since 2d] [--source ID]`。
- 测试：`tests/test_sources.py`、`test_extract.py`、`test_dedupe.py`（`httpx.MockTransport` + `tests/fixtures/`，PDF 在测试中生成），全部离线。
- 实现取舍见 ADR 0005（新增模块、并发与限速、跨信源去重、`extract_method` 列、`--limit` 口径）。

**验收结果**
- `uv run pytest -q`：52 passed；`uv run ruff check .`：通过。
- `uv run sb fetch --limit 20`（空库）：新增 216 条，失败 0 个信源，跳过 12 个（6 个 `needs_scraper`、5 个视频源与 gwern 未启用），耗时约 100 秒。
- 再次 `uv run sb fetch --limit 20`：新增 0 条，耗时约 9 秒。
- 正文提取：arxiv_html 72、feed 72、html 69、pdf 3；本次没有退回摘要的条目。

**信源实测（2026-11）**
- 修正 URL：vllm-blog → `https://vllm.ai/blog/rss.xml`（原 `blog.vllm.ai/feed.xml` 重定向后 404）；martin-kleppmann → `https://martin.kleppmann.com/feed.rss`（原 `feed.xml` 404）。
- 改为 `needs_scraper`：lmsys-sglang-blog（`lmsys.org` 常见 feed 路径均 404，页面无 feed 链接）。原本已标 `needs_scraper` 的 hazy-research、anthropic-engineering（2026-11-04 改名 `anthropic-research`）、anthropic-news、meta-ai、deepseek-news 实测确认无 RSS。
- 改为 `enabled: false`：gwern（gwern.net 的 feed 指向 substack，2021-06 后未更新）。
- 其余 rss / arxiv / hf_papers 信源均实测可用，已去掉 `# TODO verify`；本次新增 0 条的信源（horace-he、tri-dao、aphyr-jepsen、karpathy-github、lilian-weng、chip-huyen、colah、eugene-yan、qwen-blog、alignment-forum、hillel-wayne）是时间窗内没有新文章，不是故障。

**遗留问题**
- 6 个 `needs_scraper` 信源（含 Anthropic、Meta、DeepSeek 官方和 LMSYS）需要页面抓取支持，暂不采集。
- 视频源的 `channel_id` 仍待 M5 确认（两个为占位符 `TODO`）。
- 跨信源重复的论文只归属先处理的信源（见 ADR 0005）。
- `sb items list | head` 在管道提前关闭时返回码为 1（Click 对 EPIPE 的默认处理，无报错输出）。

## M2 — LLM 后端 + 分层过滤 + 分级（2026-11-04，分支 `m2-filter`）

**做了什么**
- 新增依赖 openai（DeepSeek 的 OpenAI 兼容 API）。
- `llm/`：
  - `base.py`：统一接口 `complete_json`，`Usage`，`LLMError`。
  - `deepseek.py`：JSON 模式；SDK 对网络错误 / 429 / 5xx 退避重试；pydantic 校验失败重试一次；错误信息中的密钥替换为 `***`。
  - `fake.py`：按关键词与标题哈希确定性打分。
  - `usage.py`：`llm_calls` 表，费用按价格表估算，非高峰时段半价。
  - `schemas.py`：L1 / L2 输出 schema。
  - `prompts/l1_system.md`、`l2_system.md`。
- `profile/loader.py`：解析领域掌握度表，掌握度带补充说明（如"接触过（……）"）也能识别；解析失败时给出警告，退回 profile 全文。`data/profile.md` 不存在时才从 example 复制，已存在时从不覆盖。
- `pipeline/`：
  - `l0_rules.py`：时间窗、最短正文、include / exclude 关键词、已处理跳过。
  - `l1_screen.py`：按信源轮询选候选、批量打分；模型漏掉的条目单独补评一次。
  - `l2_deep.py`：论文取 abstract + introduction + conclusion。
  - `tiering.py`：纯函数，负责排序分、时间预算、lanes、深读 / 顺延、积压。
  - `run.py`：编排；L2 前预估费用，超过 `run.max_cost_usd` 就停止；第一个调用先单独执行以预热上下文缓存。
- `db.py`：迁移 v2，新增 `assessments`、`digests`、`llm_calls` 三张表。
- CLI：`sb run [--limit N] [--no-fetch]`、`sb digest show [--date]`、`sb usage [--since 7d]`。
- settings：`llm` 补充超时 / 重试 / 并发 / max_tokens；新增 `pricing_schedule`、`run`、`filter`（l0 / l1 / l2 / score / thresholds / estimate）。
- 新增测试 `test_tiering.py`、`test_pipeline_fake.py`、`test_llm_deepseek_parse.py`，并补充 `test_cli.py`；测试用的 profile 是自造的 `tests/fixtures/profile.md`。
- 实现取舍见 ADR 0006；排序分公式与分级规则写入 `docs/design.md`。

**验收结果**
- `uv run pytest -q`：96 passed；`uv run ruff check .`：通过。
- fake 全链路（临时 `SB_DATA_DIR`，profile 从 example 生成）：L1 30 / L2 15，必读 3、值得读 6、温故 2、意外 1、速览 18，排了 99 / 105 分钟，费用 $0。
- live（DeepSeek，UTC 高峰时段）：
  - 默认 data 目录的第一次 run 发生在修复之前：L1 30 条只完成 21 条（模型漏条）；估时偏高，一篇博客被估成 90 分钟，导致只有必读 2 条和顺延 2 条；费用 $0.2209。
  - 修复（漏条补评、缓存预热、L2 prompt 增加估时锚点）后，在重置过的 scratch 副本上重跑：L1 30 / 30，L1 缓存命中 32k / 40k token；必读 3、值得读 1、温故 1、意外 1、顺延 1、速览 21、归档 2；排了 102 / 105 分钟；费用 $0.2370（L1 $0.0132，L2 $0.2238）。

**遗留问题**
- 默认 data 目录中今天的 digest 来自修复前的那次 run。未做重置（需要清空 M2 的三张表并把条目状态改回 new，属于覆盖数据，等待确认）。
- L2 占费用的约 95%；单次约 $0.22（高峰），非高峰约减半。
- 时间预算常被 1–2 篇长文占满，此时温故 / 意外 / 值得读可能为空，这是"预算为主约束"的预期行为；若希望这些 lane 有保底，需要另行决定是否为其预留预算。

## M3 — 本地 Web UI + 反馈采集 + 定时运行（2026-11-04，分支 `m3-web`）

**做了什么**
- 先处理 M2 遗留的两个决策（见"待决"）：默认 data 不重置；tiering 新增 `lane_budget_reserve`（ADR 0007，默认 refresher 15 / serendipity 10 分钟），补了 5 个单测。design.md 注明同一天多次 `sb run` 共享当日预算。
- 新增依赖：fastapi、uvicorn、jinja2、python-multipart（表单解析）。
- `web/`：
  - `app.py`：`/`、`/item/{id}`、`/history`、`POST /feedback`。
  - `templates/`：服务端渲染的中文页面。
  - `static/`：vendored 的 htmx 2.0.4 和 `style.css`，支持浅色 / 深色模式。
- `db.py`：
  - 迁移 v3：新增 `feedback` 表与 `items.read_at`。
  - 新增反馈读写、详情、历史等查询。
  - 积压改为只统计未读的必读。
- `profile/loader.py`：新增 `weak_prerequisites`，用于"建议先回炉"提示。
- `schedule.py` 与 CLI：
  - `sb serve [--host 127.0.0.1] [--port 8000]`。
  - `sb schedule install [--time HH:MM] [--dry-run]`、`sb schedule uninstall [--dry-run]`。默认本地 07:00，美东冬令时 = UTC 12:00、夏令时 = UTC 11:00，都在非高峰时段。
- README：日常使用、定时运行、cron 替代方案、HTMX 版本与来源。
- 测试：`tests/test_web.py`（TestClient、反馈校验、已读与积压、前置知识提示、定时 dry-run 与 UTC 换算），以及 `tests/test_tiering.py` 新增的预留预算单测。

**验收结果**
- `uv run pytest -q tests/test_web.py`：19 passed；`uv run pytest -q`：120 passed；`uv run ruff check .`：通过。
- `sb serve --port 8000`（默认 data，启动时迁移到 schema v3）：
  - 首页 `data-item-id` 计数 43（digest 51 条，其中 8 条归档不展示）。
  - `POST /feedback item_id=1&kind=up` 返回 200。
  - `data-budget="102/105"`。
  - `/history`、`/item/1` 返回 200；非法 kind 返回 400；不存在的 item 返回 404。
- 验收写入的那条反馈（feedback.id = 1，item 1，kind up）已从默认 data 中删除，feedback 表恢复为空。
- `sb schedule install --dry-run`：打印 plist 与将执行的 `launchctl load -w ...`；没有写入 `~/Library/LaunchAgents`，也没有调用 launchctl。

**遗留问题**
- 非 dry-run 的 install / uninstall（真正写 plist、调用 launchctl）按要求没有执行过。
- 浏览器实际点击验证待主会话进行。

## M4 — 个性化与记忆（2026-11-04，分支 `m4-profile`）

**做了什么**
- `profile/feedback.py`：近期反馈汇总（窗口、条数可配），以及 L1 few-shot 段。few-shot 接在 L1 system prompt 的 profile + 规则之后，没有正负反馈时省略。
- `profile/rewrite.py`：
  - 输入：profile 与反馈。
  - 提案：strong 模型输出结构化提案（schema `ProfileProposal`）。
  - 校验：代码按证据与掌握度规则校验。
  - 输出：生成新文本与 unified diff，未修改的表格行保留原文；写入前备份。
  - 提示词：`llm/prompts/profile_update.md`；fake 后端支持该 schema。
- `profile/tune.py`：按信源统计 👍 / 👎 / 学了 的比例，给出 trust 调整建议；YAML 用行级替换，保留注释。
- `profile/loader.py`：记录掌握度表在文本中的位置，供重建表格。
- CLI：`sb profile update [--dry-run|--apply]`（反馈不足时不调用 LLM）、`sb sources tune [--apply]`。
- Web：`/profile` 页面，可查看、编辑保存（自动备份）、生成提案（HTMX）并应用；应用时校验 sha，生成提案后 profile 被改过则返回 409。导航栏新增"画像"。
- settings 新增 `personalize` 段；`.gitignore` 加入 `config/sources.yaml`、`config/settings.yaml`；CLAUDE.md 目录约定写明这两个文件不提交。
- 规则取舍见 ADR 0008。
- 测试：新增 `tests/test_profile.py`（22 个），使用 fixture profile、临时 SB_DATA_DIR 与临时 CONFIG_DIR。

**验收结果**
- `uv run pytest -q tests/test_profile.py`：22 passed；`uv run pytest -q`：142 passed；`uv run ruff check .`：通过。
- 默认 data 上运行 `sb profile update --dry-run`：输出"无足够反馈，不提议修改（…共 0 条…）"，没有调用 LLM，llm_calls 中无 PROFILE 记录。
- 临时 SB_DATA_DIR（example profile + 复制的 brain.db + 构造的 6 条反馈）+ `SB_LLM_BACKEND=fake`：
  - `--dry-run` 打印 3 处修改的 diff：新增 2 行掌握度，"不想看的内容"段追加 1 行。
  - `--apply` 写入后，`profile_history/` 下有 1 个备份，内容与原 example 一致。
- 默认 data 上运行 `sb sources tune`：46 个信源都没有反馈，提示样本不足，没有建议。

**遗留问题**
- 段落修改只支持追加 / 删除整行；更大的改写需要在 `/profile` 手动编辑。
- 真实 DeepSeek 的提案质量还没验证：默认 data 没有反馈，也不能改用户的真实 profile。

## M5 — 视频讲座、长内容与经典回补（2026-11-04，分支 `m5-longform`）

**做了什么**
- 新增依赖：youtube-transcript-api（直接读取字幕）、yt-dlp（前者失败时退回，只取字幕、不下载视频）。
- `sources/youtube.py`：解析频道 RSS（video id、Shorts 链接、简介）。`sources.example.yaml` 中 5 个视频频道的 channel_id 已查实；默认启用 karpathy-youtube（max_age_days 放宽到 730）和 gpu-mode，其余仍为 false。
- `extract/transcript.py`：
  - 字幕：先人工字幕后自动字幕，限英文 / 中文。
  - 限流：全局最小间隔，HTTP 错误退避重试；被封禁时只退回 yt-dlp 一次，不用代理和 cookie。
  - 存储：每约 30 秒合并为一段 `[mm:ss]` 文本，存入 content。
  - 时间戳工具：解析、生成跳转链接。
- `db.py` 迁移 v4：新增 `items.is_backfill`、`items.duration_seconds`；条目状态新增 `backfill_l1`。
- L0：排除 Shorts 和短于 `min_video_minutes` 的视频；无字幕视频不按正文长度排除，也不进入 L2。
- `pipeline/l2_deep.py`：
  - 长内容 map-reduce：分块后 cheap 模型逐块提要（L2_MAP），strong 模型汇总（L2）；单条精读时各块并发。
  - 费用预估同时覆盖 map 与 reduce。
  - 视频要点带时间戳。
- `pipeline/run.py`：
  - 重构为 `_Runner`，L1 / L2 逻辑复用。
  - 新增回补步骤：每天 `backfill.daily_limit` 条，先粗筛回补池，再按优先级选出做 L2，只进温故栏，没排上的回到池中。
  - 新增 `deep_one`，供 `sb deep` 和 Web 使用。
- `sb deep <item_id> [--force]`；`sb fetch` 输出回补条数和无字幕原因；`sb run` 输出回补统计。
- Web：
  - 速览条目和详情页增加"精读"按钮（HTMX，旁注"将调用 strong 模型"）。
  - 视频要点渲染为时间戳链接。
  - 显示"无字幕 / 经典回补"标记。
  - `/profile` 的"生成修改提案"旁增加费用提示。
- karpathy-github、lilian-weng、colah 设为 `backfill: true`。
- 设计取舍见 ADR 0009。
- 测试：新增 `tests/test_youtube.py`（12）、`test_longform.py`（9）、`test_backfill.py`（7）。

**验收结果**
- `uv run pytest -q tests/test_youtube.py tests/test_longform.py tests/test_backfill.py`：28 passed；`uv run pytest -q`：170 passed；`uv run ruff check .`：通过。
- `sb fetch --source karpathy-youtube --limit 2`（真实网络）：新增 2 条，youtube-transcript-api 直接拿到字幕，没有被限流。
  - item 217 "How I use LLMs"：时长 2h11m，13.1 万字符。
  - item 218 "Deep Dive into LLMs like ChatGPT"：时长 3h31m，因 `content_max_chars` 截断为 20 万字符。
- `sb deep 217`（真实 DeepSeek，UTC 高峰）：
  - 12 段 map + 1 次汇总，耗时 3:05（map 串行）；
  - 6 条带 `[mm:ss]` 的要点，每条附 `watch?v=…&t=…` 链接；
  - 预估 $0.040，实际 $0.0568。
- 之后把 map 改为并发，并调高输出 token 的预估。`sb deep 218`：18 段 map + 汇总，耗时 1:44，预估 $0.103，实际 $0.0722。
- `sb fetch --source lilian-weng`（回补）：新增 53 条，全部进入回补池，耗时 52 秒；未触发 L2。

**遗留问题**
- 超过约 3.5 小时的字幕会被 `fetch.content_max_chars`（20 万）截断，后半段不参与精读；如需完整，可以单独为视频放宽上限。
- 频道 RSS 只有最近 15 个视频，看不到 Karpathy 早期的系列课程。
- lilian-weng 的 feed 中有一条发布时间为 0001-01-01 的条目（疑似站点的非文章页面），已进入回补池，L1 会自行判断。
- 默认 data 中的回补池（53 条）会在下次 `sb run` 时开始粗筛（每次最多 10 条）。

## M6 — 知识 Wiki（LLM-Wiki 闭环）（2026-11-04，分支 `m6-wiki`）

**做了什么**
- M5 遗留：视频字幕单独上限 `transcript_max_chars`；发布时间合理性检查（`sources/base.plausible`）；回补中时间未知的短页不入库。
- 新增依赖 markdown（Web 渲染 wiki 页面）。
- `wiki/store.py`：布局与初始化、slug 规范化与路径校验、frontmatter 读写、index 重建、log 追加、正文的受限编辑。
- `wiki/ingest.py`：结构化提案 `WikiPlan`（prompt `wiki_ingest.md`），由代码校验后落盘；`wiki_ingests` 表保证幂等；新概念的掌握度取自 profile。
- `wiki/lint.py`：断链、缺失页、孤立页、缺字段、index 不一致；`--llm` 检查矛盾。
- `wiki/review.py`：SM-2 简化版、到期列表、复习写回。
- `wiki/loop.py`：L1"已知知识"、到期概念的相关条目、前置知识与概念页匹配。
- `pipeline/run.py`：L1 的 user 消息附"已知知识"；到期概念作为只进温故栏的候选参与分级，写入 `digest_concepts`。
- `db.py` 迁移 v5：新增 `wiki_ingests`、`digest_concepts`。
- CLI：`sb wiki ingest [ID] [--pending] [--force]`、`sb wiki lint [--llm]`、`sb wiki due [--date]`、`sb wiki review <slug> <结果>`；`sb run` 会使用 wiki；`digest show` 显示概念复习。
- Web：`/wiki`、`/wiki/page/<slug>`、复习按钮（HTMX）；首页温故栏显示概念复习条目及相关条目；"建议先回炉"链接到 wiki 页面；导航栏新增 Wiki。
- 规则取舍见 ADR 0010。
- 测试：新增 `tests/test_wiki.py`（16）；`test_backfill.py` 与 `test_youtube.py` 补充了 M5 遗留项的测试。

**验收结果**
- `uv run pytest -q tests/test_wiki.py`：16 passed；`uv run pytest -q`：190 passed；`uv run ruff check .`：通过。
- 默认 data：
  - `sb wiki ingest --pending`：报告 0 条待 ingest，并初始化了 `data/wiki` 骨架（空 index、log）。
  - `sb wiki lint`：0 项问题。
- 真实 DeepSeek 演示：
  - 环境：临时 SB_DATA_DIR（复制 brain.db，profile 用 example），为 item 217 插入一条"学了"反馈。
  - `sb wiki ingest --pending`：新建 4 个概念页（token、context-window、tool-use、reasoning-model）和 1 个 paper 页（how-i-use-llms）。
  - 费用：预估 $0.0085，实际 $0.0160（非高峰；输出 7654 token，之后已把输出预估调到 8000）。
  - `sb wiki lint`：1 项（paper 页是孤立页，属预期）。
  - `sb wiki due`：今天 0 个，明天 4 个。

**遗留问题**
- 名字匹配是子串匹配（"已知知识"、相关页面、前置知识），可能漏配或误配。
- 受限编辑无法删除段落，需要手动在 Obsidian 或编辑器里改。

## M6 修复 — wiki ingest 的 schema 校验失败（2026-11-04，分支 `m6-wiki-ingest-fix`）

**问题**：在 main 上复跑真实 ingest 演示时失败（`模型输出 2 次未通过 schema 校验：1 validation error for WikiPlan`，花费 $0.0172）。

**根因**：
- 复现时 `finish_reason = length`，`completion_tokens = 4096`，其中 `reasoning_tokens = 3298`。deepseek-v4-pro 是推理模型，推理 token 也计入 `max_tokens`，所以正文 JSON 被截断。
- 推理长度每次不同，因此结果不稳定。原来的重试参数完全相同，仍会被截断。

**修复**（ADR 0011）：
- strong 模型的 `max_tokens` 默认提高到 8192。
- 遇到截断时，重试把 `max_tokens` 翻倍（上限 `max_tokens_cap` 16384），并要求输出更精简。
- 校验失败重试时，把"字段路径: 原因"反馈给模型；最终错误信息里也带字段路径。
- WikiPlan 宽容解析：可安全修正的偏差直接修正，单个非法操作只丢弃该操作并在拒绝列表中报告。
- 测试：
  - 新增 fixture `wiki_plan_truncated.json`、`wiki_plan_malformed.json`，均为脱敏后只保留结构的失败样例；
  - `test_llm_deepseek_parse.py` 新增 4 个测试，`test_wiki.py` 新增 3 个测试。

**验收**：
- `uv run pytest -q`：197 passed；`uv run ruff check .`：通过。
- 在同一个临时目录 `m6live.D3CQ` 中真实运行 `sb wiki ingest --pending`：
  - 一次成功，completion 3773 token，没有截断；
  - 新建 4 个概念页和 1 个 paper 页；
  - 费用 $0.0076（非高峰）；
  - `sb wiki lint`：0 项。

## Backlog — sitemap 信源（2026-11-04，分支 `backlog-sitemap-source`）

**做了什么**（ADR 0012）
- `sources/sitemap.py`：新信源类型 `type: sitemap`。用标准库 `xml.etree` 解析 urlset（不支持 sitemap index，遇到时报错）；按 `url_pattern` 正则筛选 URL；发布时间优先级为 URL 中的日期 → 正文页日期 → `<lastmod>`（仅 `use_lastmod: true`），都经过 `plausible()`。
- `models.py`：`SourceType` 加 `sitemap`；`SourceConfig` 加 `url_pattern`、`use_lastmod`（只允许用于 sitemap，正则在加载时校验）；`RawEntry` 加 `page_meta`。
- `extract/html.py`：`extract_page_meta`（trafilatura 提取标题 / 作者 / 日期）；`ingest.extract_content` 在 HTML 分支对 sitemap 条目补全标题 / 作者，URL 无日期时用页面日期覆盖 lastmod。其余流程（时间窗、每源最新 N 再去重、已入库 URL 不抓正文页、日期未知条目的非文章页判断）沿用 `ingest.collect`，没有另设规则。
- `config/sources.example.yaml`：`lmsys-sglang-blog`、`anthropic-news` 改为 `type: sitemap`，去掉 `needs_scraper`。`anthropic-engineering` 当时保持 `needs_scraper`（后续改为 `anthropic-research`，见下）。
- 测试：`tests/test_sitemap.py`（22 个离线 + 1 个 live），fixture `sitemap_dated.xml`、`sitemap_lastmod.xml`、`sitemap_article.html`。

**实测（2026-11）**
- LMSYS：sitemap 143 个 URL，`url_pattern` 保留 137 篇带日期的文章（排除首页、`/blog` 列表页、About 等）；lastmod 全部是同一个构建时间。
- Anthropic：sitemap 589 个 URL。对 lastmod 最新的 14 篇新闻比较页面的 `datePublished`：7 篇一致或差 1–3 天，1 篇差 5 天，6 篇是老文章被刷新（最早实际发布于 2025-09-12）。结论：lastmod 只能用来选候选，不能当发布时间；页面日期（trafilatura 提取，与 JSON-LD 一致）可信。
- Anthropic engineering 的文章在 sitemap 中只出现在 `/research/<slug>` 下，与研究文章混在一起，sitemap 无法单独接入。

**验收结果**
- `uv run pytest -q`：219 passed（原 197 + 新增 22）；`uv run ruff check .`、`uv run ruff format --check .`：通过；`uv run pytest -q -m live tests/test_sitemap.py`：1 passed。
- 临时目录（`SB_LLM_BACKEND=fake`）真实运行 `sb fetch --source <id> --limit 5`：
  - lmsys-sglang-blog：新增 5（"HiCache Across Multi-Parallelism and Distributed Serving" 2026-11-02 等，标题与日期正确）；再跑一次新增 0、重复 5。
  - anthropic-news：新增 5（"Expanding our partnership with GSA …" 2026-10-27 等，日期为页面日期而非 lastmod）；再跑一次新增 0、重复 5。`--limit 20` 时再新增 2 条，其中 1 条是 lastmod 被刷新的老文章（页面日期 2026-09-01），之后由 L0 时间窗过滤。

**遗留问题**
- ~~Anthropic engineering 仍为 `needs_scraper`~~：已按用户选择改为经 `/research/` 接入（见下）。
- Hazy Research、Meta AI（无 sitemap）、DeepSeek 仍在 Backlog。
- `anthropic-news` 的 `url_pattern` 里排除了 8 个分类页，站点新增分类页时需要更新。

**后续：`anthropic-research`（2026-11-04，分支 `backlog-anthropic-research`）**
- 用户选择用 `/research/` 前缀接入 engineering 文章。`config/sources.example.yaml` 中 `anthropic-engineering` 改名为 `anthropic-research`（内容已不只是 engineering；默认 DB 中该 id 从未入库过条目，改名不影响数据）：`type: sitemap`、`use_lastmod: true`、`url_pattern: '^https://www\.anthropic\.com/research/[^/]+$'`，tags 改为 `[research, harness, agents]`，trust / role / max_age_days 不变，去掉 `needs_scraper`。
- 实测 sitemap 中 `/research` 下 213 个 URL 全部有 lastmod：1 个 `/research` 列表页、5 个 `/research/team/*` 团队页由正则排除，其余 207 个单段 slug 都是文章页。
- 临时目录（`SB_LLM_BACKEND=fake`）`sb fetch --source anthropic-research --limit 5`：新增 5（"Progress on provable inference for large language models" 2026-11-02 等；另外 4 条是 lastmod 被批量刷新的老文章，页面日期 2026-03-23 至 2026-10-01，与页面 `datePublished` 一致）；再跑一次新增 0、重复 5。

## M7 — 反馈语义与 Web 运维（2026-11-04，分支 `m7-web-ops`）

**做了什么**（ADR 0013）
- 文章反馈：
  - 改为两组：读之前（稍后读 / 不感兴趣）、读完后（太浅 / 有收获 / 太难 / 没价值）；
  - 每个条目的当前状态 = 最新一次点击，再点高亮按钮记录 `clear` 撤销；读完后四种写 `read_at`；
  - 新页面 `/later`，首页显示"稍后再看：N 条"；积压排除稍后读 / 不感兴趣。
- 个性化：
  - L1 few-shot：正例有收获，反例不感兴趣 / 没价值，校准样例太浅 / 太难；
  - 近期"太难"条目的 L2 前置知识注入 L1 user 消息（`personalize.too_hard_prereq_max_chars`，默认 600）；
  - profile 证据规则：升级需要太浅，有收获只用于 陌生 → 接触过，降级需要太难，每次一级；
  - sources tune：有收获为正，不感兴趣 / 没价值为负。
- wiki：
  - `--pending` = 当前状态为有收获；
  - 新概念页从"接触过"起步，首次复习间隔 `wiki.first_review_days`（3 天）；
  - 复习新增"需要回炉"（立即到期）、"已扎实"（间隔 ≥ `wiki.mastered_interval_days`，30 天）；
  - 原文目录移到 `data/wiki/raw`。
- 运维：
  - `ops.py`：`run_once` / `ingest_items` / `apply_trust`，CLI 与 Web 共用；`data/run.lock` 用 `fcntl.flock`；
  - `web/tasks.py`：后台线程任务，HTMX 2 秒轮询；
  - 首页"编进 wiki"，`/ops`（用量、立即运行、高峰提示、trust 建议），`/wiki` 体检按钮。
- 信源管理 `/sources`：
  - 列表含最近抓取结果（schema v6 `sources.last_fetch_*`）、入库数、正 / 负反馈数；
  - 试抓预览后添加，启用 / 停用，删除二次确认；
  - 写 `config/sources.yaml`：先从 example 复制，原子写，注释不保留。
- 知识图谱：`/wiki/graph` 与 `/wiki/graph.json`，前端用 vendored 的 Cytoscape.js 3.34.4。版本、来源与 sha256 见 design.md / ADR 0013。没有新增 Python 依赖。
- 测试：
  - 新增 `test_feedback.py`（11）、`test_ops.py`（9）、`test_sources_web.py`（5）、`test_graph.py`（4），`test_wiki.py` 新增 1 个（raw 目录）；
  - 因语义变更修改了 `test_profile.py`、`test_web.py`、`test_wiki.py` 中的旧测试（反馈类型改名、证据规则、新概念页掌握度、raw 路径）。

**验收结果**
- `uv run pytest -q`：251 passed；`uv run ruff check .`、`uv run ruff format --check .`：通过。
- roadmap M7 的验收命令在 `mktemp -d` 临时目录中全部实际运行过（fake LLM，端口 8765）：
  - 首页 5 条条目都带两组按钮；
  - `POST /feedback kind=gained` 返回"已记录：有收获"，`read_at` 已设置；
  - `/later`、`/ops`、`/sources` 正常；
  - 后台 wiki ingest 状态为 done；
  - `/wiki/graph.json` 返回 3 个节点、2 条边；
  - 持锁时 `sb run --no-fetch` 被拒绝，exit=1。
- 浏览器中手动检查：首页按钮、后台 ingest 进度与结果链接、图谱渲染（无控制台错误）、`/ops`、`/sources` 都正常。

**遗留问题**
- 后台任务只在内存中，Web 服务重启后进行中的任务丢失；Web 中 run 与 ingest 并发时依靠 SQLite 锁等待。
- `/sources` 写回会丢失 sources.yaml 的注释（已在页面与 README 注明）。
- `profile/loader.mastery_for` 已无调用方，保留未删；`wiki.ingest.apply_plan` 的 `profile` 参数保留但不再使用。
- 已有页面中旧的 `../../../raw/<id>.md` 链接在 Obsidian 中会失效（默认 wiki 为空，无影响）。

## 默认模型改为 deepseek-flash（2026-11-04，分支 `flash-default`）

- 用户判断 deepseek-v4-pro 性价比低：贵很多，但没有明显更聪明。因此 cheap / strong 两级默认都改为 `deepseek-flash`（ADR 0014），涉及 `config/settings.example.yaml` 与 `LLMSettings` 的默认值。两级机制和 v4-pro 的价格条目都保留，可在 `config/settings.yaml` 中切回。
- `max_tokens` 保持不变（cheap 4096 / strong 8192）。`llm_calls` 表不记录 reasoning_tokens，无法从已有数据判断 flash 是否返回推理 token。已有数据中 flash 的最大 completion 为 3771（L2_MAP），v4-pro 的 L2 最大为 7324。8192 的上限和截断后的翻倍重试对 flash 同样适用。
- 测试：`test_llm_deepseek_parse.py` 的分层测试改为显式配置 strong = v4-pro（默认两级相同，已经无法检验分层），并新增一个默认值测试。

## M8 — 深度速读与前置知识（2026-11-04，分支 `m8-deep-summary`）

**做了什么**（ADR 0015）
- 预算：
  - 深读条目按 `deep_summary_minutes`（15）占用预算，速读时间也放不下才顺延；
  - schema v7 新增 `digests.budget_minutes`（旧行取 est_minutes）与 `item_ai` 缓存表；
  - 首页"今日已排"、`sb digest show`、同日多次 run 都按占用预算计算；卡片显示"速读约 15 分钟 · 全文约 90 分钟"。
- 深度速读：
  - `pipeline/summary.py` 读全文，长内容 cheap 分块（SUMMARY_MAP）后由 strong 汇总（SUMMARY），视频保留时间戳；
  - 结果缓存，重新生成需要确认；
  - 入口：`sb summary`、item 页与深读卡片上的按钮（后台任务）。
- 补前置：
  - 有速读时只用速读的前置知识，否则用 L2 的（名字轻量归一后去重；最初的合并做法在真实运行中约一半是近重复，已改）；wiki 已有的给链接与掌握度；
  - 没有的用一次 strong 调用（PREREQ）生成讲解并缓存，同时列出库中最多 3 条讲解类文章；
  - "存为概念页"不调用 LLM；
  - 入口：`sb prereq`、item 页按钮。
- 费用提示改为按当前模型价格估算的"非高峰 – 高峰"区间（替换按 v4-pro 写的"约几美分"）。
- 测试：
  - 新增 `test_summary.py`（12）、`test_budget.py`（3），`test_tiering.py` 新增 2 个；
  - 因语义变更修改了 `test_tiering.py` 中的 2 个旧测试，以及 `top_minutes` 辅助函数。

**验收结果**
- `uv run pytest -q`：269 passed；`uv run ruff check .`、`uv run ruff format --check .`：通过。
- roadmap M8 的验收命令已在 `mktemp -d` 临时目录中全部实际运行（fake LLM，端口 8765）。
- 默认数据副本的对比（fake 后端，源文件只读复制）：
  - 今天（2026-11-04）再跑 `sb run --no-fetch`：main 与本分支结果相同，都是顺延 7 条、今日已排 102 / 105。原因是当天先前 run 已排的 2 条必读按旧规则占了 102 分钟（迁移后旧行的 budget_minutes = est_minutes），剩余 3 分钟放不下 15 分钟的速读。
  - 模拟第二天（2026-11-05，同一份副本）：

    | | 顺延 | 前排 | 今日已排 |
    |---|---|---|---|
    | main | 6 | 必读 2 / 温故 2 / 值得读 2 | 103 / 105 |
    | 本分支 | 1 | 必读 3 / 值得读 3 / 温故 1 / 意外 1 | 103 / 105 |

    本分支中 6 篇 80–110 分钟的论文各按 15 分钟进入前排。

**遗留问题**
- 升级当天先前 run 已占用的预算按全文计，第二天起才生效。
- AI 讲解未经人工核对。
- 深度速读按全文输入，费用高于 L2，但都是按需触发。
- 补前置在 Web 中是同步请求（一次调用，约半分钟）。

## M9 — 手动运行与信源产出率（2026-11-05，分支 `m9-manual-run`）

**做了什么**（ADR 0016）
- 运行方式开关：
  - `/ops` 显示当前模式（每天 HH:MM 自动 / 手动）以及 LaunchAgent 是否已加载；
  - "改为手动 / 开启每日自动"按钮需要确认，并提示所选时间是否落在高峰；有运行在进行时拒绝改为手动；
  - `schedule.status / install / uninstall` 由 CLI 与 Web 共用；
  - 测试通过 `SB_LAUNCH_AGENTS_DIR`（conftest 中 autouse）指向临时目录，不碰真实的 LaunchAgents 与 launchctl。
- 首页"开始今日过滤"：
  - 今天还没有 digest 时显示按钮、耗时与费用区间，可勾选不限时间窗；
  - 点击后在后台运行并轮询，完成后整页刷新；
  - 锁被占用时显示"正在运行"；今天已运行过时只留"再运行一次"。
- 不限时间窗：`sb run --all-time` 与 Web 勾选项。collect 不截断（每源仍取 fetch_limit 条），L0 对新条目 ignore_age。
- 速览与归档折叠为 `<details>`，折叠区域内有反馈按钮。
- 信源产出率：
  - `/sources` 显示近 30 天的入库、精读、前排、正 / 负；
  - 满足条件的信源标记"低产出，建议停用"，并给出停用按钮；
  - `sb sources tune` 只读列出低产出信源。
- 测试：新增 `tests/test_manual_run.py`（9 个）；conftest 新增 autouse fixture，隔离 LaunchAgents 目录。没有修改旧测试。

**验收结果**
- `uv run pytest -q`：279 passed；`uv run ruff check .`、`uv run ruff format --check .`：通过。
- roadmap M9 的验收命令已在 `mktemp -d` 临时目录中全部实际运行（fake LLM，端口 8765，临时 LaunchAgents 目录）。
- 默认数据副本对比（`sqlite3 .backup`，fake 后端，`sb run --no-fetch`）：
  - **按副本原样**：带与不带 `--all-time` 的结果相同，都是 L0 检查 0 条、顺延 2 条、今日已排 105 / 105。原因是副本里没有待处理的常规新条目（57 条 new 都在回补池），`--all-time` 只影响本次的新条目。
  - **把 30 条曾因"超出时间窗"被 L0 排除的条目重置为 new 后再对比**：
    - 不带 `--all-time`：L0 排除 30 条（超出时间窗 30），L1 送入 0 条；
    - 带 `--all-time`：L0 排除 0 条，L1 送入 30 条，L2 选中 15 条，分级为顺延 3、速览 29。当天预算在副本里已经用满，所以新条目都进了速览。

**遗留问题**
- 不限时间窗的首次运行：L1 在高峰时段约 $0.5，可能触发 `run.max_cost_usd` 而跳过 L2（详见 ADR 0016），建议非高峰运行或临时调高上限。
- "今天是否已运行"以 digest 为准，没有产出的运行不算。
- 只有使用 run.lock 的代码（M7 起）发起的运行才能被检测到。

## M10 — 筛选、信源主页与运维设置（2026-11-05，分支 `m10-filters-settings`）

**做了什么**（ADR 0017）
- 筛选：首页与 `/history` 有形式（`web/filters.item_form` 纯函数推导）和类型（L1 content_type）两排 chip，通过 `?form=&ctype=` 组合。只影响显示，lane 计数按筛选结果，被筛空的 lane 显示空状态。
- 信源主页：
  - 新增可选的 `homepage` 配置，没配时按类型推导；
  - RSS 的 channel `<link>` 在抓取时存入 `sources.homepage`（schema v8）；
  - 只输出 http(s) 链接，`rel="noopener noreferrer"`；
  - "进入前排"改为"进入推荐"，并加 tooltip。
- 配置：
  - `config/settings.yaml` 深合并覆盖在 example 之上；
  - 新增 `SB_CONFIG_DIR` / `SB_ENV_FILE` 覆盖路径；
  - CLAUDE.md 中的配置规则同步更新。
- `/ops` 设置：
  - API key 只显示状态与来源；写入或清除 `.env`：原子写、chmod 600、立即生效；环境变量优先时给出提示；
  - 测试连接（stage PING）；
  - cheap / strong / backend 只把与 example 不同的键写入 settings.yaml，可以恢复默认。
- CSRF / Host middleware：
  - Host 必须是本机地址或 `serve --host` 的值；
  - 修改类请求的 Origin / Referer 必须同源，两者都没有时放行。
- 测试：
  - 新增 `tests/test_m10.py`（27 个）；
  - conftest 新增两个 autouse fixture：一个把 config 目录与 .env 指向临时路径，一个把 TestClient 的 Host `testserver` 加入白名单（仅测试中）；
  - `test_manual_run.py::test_low_yield_sources` 因"进入前排"改名为"进入推荐"而更新了两处字符串。

**验收结果**
- `uv run pytest -q`：306 passed；`uv run ruff check .`、`uv run ruff format --check .`：通过。
- roadmap M10 的验收命令已在 `mktemp -d` 临时目录中全部实际运行（fake LLM，端口 8765；data、config、.env、LaunchAgents 都是临时路径）：
  - `.env` 权限为 600，页面不回显 key；
  - settings.yaml 只包含改动的那个键；
  - 跨源 POST 与恶意 Host 都返回 403，同源与无头请求返回 200。

**遗留问题**
- 非浏览器客户端（没有 Origin / Referer）不受 CSRF 校验，这是有意的取舍（ADR 0017）。
- 筛选状态下不显示概念复习。
- 通过环境变量设置的 key 无法在页面上修改。

## M11 — 信源手动维护与手动添加文章（2026-11-06，分支 `m11-manual-sources`）

**做了什么**（ADR 0018）
- 反馈与 trust 解耦：
  - 删除 trust 建议与写入：`source_stats` / `_suggest` / `apply_trust_changes` / `ops.apply_trust`、`/ops` 的应用按钮与 `POST /ops/tune`、`sb sources tune --apply`、`personalize.tune_*`；
  - `sb sources tune` 改为只读统计；
  - `/sources` 显示各信源反馈分布，纯参考。
- `sources_file.py`：
  - `config/sources.yaml` 按条目文本块追加 / 删除 / 改 enabled，保留注释；写入前校验，原子写；
  - 支持 `sources: []`；首次编辑时复制 example 原文（含注释）。
- 信源目录：
  - 列出 example 中未添加的信源（主页、论文类标记），可预览（只解析、不写库）、原样追加；
  - 已配置的信源也可预览。
- 空信源：`sb fetch` / `sb run` / 首页给出提示，不调用 LLM。
- 手动添加文章：
  - 入口：`sb add`、`/add`（导航"添加"，稍后读页有链接）；
  - 条目归到虚拟信源 `manual`、状态 `manual`，不进 L1 / L2 / 分级 / 预算；
  - 准备读 = later，已读 = 读后反馈或"已读、无评价"（只设 read_at）；
  - 可选正文粘贴；"已读 + 有收获"可直接编入 wiki。
  - "待编进 wiki"在没有 digest 时也显示。
- 测试：
  - 新增 `test_sources_catalog.py`（9）、`test_manual_add.py`（7）；
  - 因语义变更修改的旧测试：
    - `test_profile.py`：3 个 trust 建议相关测试换成反馈分布与只读 CLI 测试；
    - `test_feedback.py`：tune 计数测试改为反馈分布；
    - `test_ops.py`：`/ops` 页测试去掉 trust 应用部分；空信源 `sb run` 的期望改为友好提示；
    - `test_sources_web.py`：写回保留注释；
    - `test_m10.py`：CSRF 的 Referer 用例改用仍存在的路由。

**验收结果**
- `uv run pytest -q`：320 passed；`uv run ruff check .`、`uv run ruff format --check .`：通过。
- roadmap M11 的验收命令已在 `mktemp -d` 临时目录中全部实际运行（fake LLM，端口 8765），包括：
  - 空信源提示；
  - 目录 46 条；预览 lmsys 解析到 138 条；
  - 添加后 sources.yaml 保留头部注释，条目原样追加；toggle 只改 enabled；
  - `sb add` 新增与已存在；`/add` 批量中一条新增、一条失败；
  - 待编入为 1。

**遗留问题**
- 用 flow 风格（`- {id: …}`）手写的条目无法按块定位。
- 旧 settings.yaml 中的 `tune_*` 键会被静默忽略。
- 手动条目不进每日推荐。

## M11 修复 — RSS 主页兜底、/add 布局、DOI / PDF 导入兜底（2026-11-06，分支 `m11-fixes`）

**做了什么**（ADR 0019）
- RSS 信源主页：优先级为 配置 > 已记录的 channel link > feed URL 的站点根。feeds.* 子域与 feedburner 等托管域名不给链接。"预览"时显示并记录 channel link，不写 items。
- `/add` 改为纵向表单：
  - 每个字段 label 在上、输入框整宽；URL 框 6 行，正文粘贴框 8 行；
  - 状态 / 已读时 / 兜底三组 fieldset，长说明放在下方小号灰字；
  - 选"准备读"时用纯 CSS（`:has`）把"已读时"一组调淡，无 JS 也可用。
  - 截图在 1280 与 375 宽下检查过。
- DOI：识别 URL 中的 DOI 并查 Semantic Scholar。
  - 有 arXiv → 走 arXiv 流程；有开放获取 PDF → 用 PDF；否则只导入标题 + 摘要（`abstract_only`，结果显示"新增（仅摘要）"）；
  - 规范 URL 为 `https://doi.org/<doi>`。
- 失败原因具体化（403 / 404 / 429 / 超时 / 机器人验证页 / 不是文章页），并提示"可粘贴正文或上传 PDF"。
- PDF 上传兜底：`/add` 的上传框与 `sb add --pdf`，≤ 30MB、只接受 PDF；`python-multipart` 已是现有依赖。已存在的"仅摘要"条目再次添加时，可以用上传的 PDF 或粘贴的正文补全正文。
- 测试：
  - 新增 `tests/test_manual_fixes.py`（14 个 + 1 个 live），fixture 为 `s2_arxiv.json`、`s2_oapdf.json`、`s2_abstract.json`；
  - 修改了 `test_m10.py` 中两处主页断言（rss 现在有兜底链接）和 `test_manual_add.py` 中一处失败原因（现在更具体）。

**验收结果**
- `uv run pytest -q`：334 passed；ruff check / format 均通过。
- 在临时目录用真实网络对 Borg 的 ACM 链接运行 `sb add --read`（fake 后端）：
  - 第一次尝试遇到 S2 限流（429）且页面返回 403，输出了两边合并的失败原因；
  - 再试一次成功："新增（仅标题，S2 没有摘要） #1 Large-scale cluster management at Google with Borg"，作者与年份来自 S2，规范 URL 为 `https://doi.org/10.1145/2741948.2741964`。

**遗留问题**
- 未带 key 的 S2 请求偶尔会被 429 限流，需要稍后重试。
- Borg 在 S2 中没有摘要，所以导入后正文只有标题，建议再次添加时上传 PDF（如 research.google 上的版本）来补全正文。

## M12 — html_index 信源与论文导入增强（2026-11-06，分支 `m12-index-papers`）

**做了什么**（ADR 0020）
- 信源目录：每个条目都写了 `homepage`，指向博客列表页或频道页，全部实测（核对表见下）。
- 新信源类型 `html_index`：
  - 解析列表页 `<a href>`，按 `url_pattern` 过滤、去重、保持顺序，可选 `max_links`；
  - 列表页结构化日期优先，其次正文页 meta；
  - 目录新增 `sglang-blog`。
- 手动导入：
  - `citation_pdf_url` 优先下载 PDF，citation_* 补元数据；
  - DOI 查 S2，Crossref 兜底；
  - Retry-After 有上限（10 秒）；可选 `S2_API_KEY`，`/ops` 可设置。
- 跨标识去重（schema v9：`items.doi` / `items.arxiv_id`）：按规范 URL → DOI → arXiv id 查重，更完整的正文会补全"已存在"条目；同名手动条目只提示。
- "正文不完整"：详情页 / 稍后读显示徽标，详情页可补全；新增 `sb items incomplete`。
- 已存在条目重新抓取：不完整的条目再次导入同一链接时自动重抓，仅在更完整时替换；manual 条目详情页"重新抓取"按钮；`sb add <url> --refetch`（审阅后补充，便于补全 M12 之前导入的条目）。
- 测试：
  - 新增 `test_html_index.py`（8 个 + 1 个 live）、`test_paper_import.py`（14 个）；
  - 修改的旧测试：
    - `test_m10.py` / `test_manual_fixes.py` 中检验主页推导的两个测试，改用去掉 homepage 的配置，因为 example 现在写了明确的 homepage；
    - `test_m10.py` 中 schema 版本断言改为 `len(MIGRATIONS)`。

**homepage 核对表**（2026-11-06 用浏览器 UA 实际请求）

| id | homepage | HTTP | 备注 / 页面标题 |
|---|---|---|---|
| vllm-blog | https://vllm.ai/blog | 200 | Blog / vLLM |
| lmsys-sglang-blog | https://lmsys.org/blog/ | 200 | 重定向到 www.lmsys.org/blog/ |
| sglang-blog | https://www.sglang.io/blog | 200 | SGLang Blog – Releases, Benchmarks &amp; Announcements |
| pytorch-blog | https://pytorch.org/blog/ | 200 | Blog - PyTorch |
| horace-he | https://www.thonking.ai/ | 200 | Thonk From First Principles / Horace He / Substack |
| tri-dao | https://tridao.me/blog/ | 200 | Blog / Tri Dao |
| hazy-research | https://hazyresearch.stanford.edu/blog | 200 | Hazy Research |
| tim-dettmers | https://timdettmers.com/ | 200 | Tim Dettmers &mdash; Making deep learning accessible. |
| chips-and-cheese | https://chipsandcheese.com/ | 200 | Chips and Cheese / Substack |
| marc-brooker | https://brooker.co.za/blog/ | 200 | Marc Brooker's Blog - Marc's Blog |
| murat-demirbas | https://muratbuffalo.blogspot.com/ | 200 | Metadata |
| aphyr-jepsen | https://aphyr.com/posts | 200 | Aphyr - Posts |
| martin-kleppmann | https://martin.kleppmann.com/archive.html | 200 | Martin Kleppmann&rsquo;s website |
| karpathy-github | https://karpathy.github.io/ | 200 | Andrej Karpathy blog |
| karpathy-bearblog | https://karpathy.bearblog.dev/blog/ | 200 | Blog – karpathy |
| lilian-weng | https://lilianweng.github.io/ | 200 | Lil&#39;Log |
| sebastian-raschka | https://magazine.sebastianraschka.com/archive | 200 | Archive - Ahead of AI |
| chip-huyen | https://huyenchip.com/blog/ | 200 | Blog |
| colah | https://colah.github.io/ | 200 | Home - colah's blog |
| interconnects | https://www.interconnects.ai/archive | 200 | Archive - Interconnects AI |
| hf-blog | https://huggingface.co/blog | 200 | Hugging Face – Blog |
| anthropic-research | https://www.anthropic.com/research | 200 | Research \ Anthropic |
| simon-willison | https://simonwillison.net/ | 200 | Simon Willison’s Weblog |
| hamel-husain | https://hamel.dev/ | 200 | Hamel Husain’s Blog – Hamel's Blog |
| eugene-yan | https://eugeneyan.com/writing/ | 200 | Writing • Eugene Yan |
| openai-news | https://openai.com/news/ | 200 | OpenAI News / OpenAI |
| anthropic-news | https://www.anthropic.com/news | 200 | Newsroom \ Anthropic |
| google-deepmind | https://deepmind.google/blog/ | 200 | /discover/blog/ 重定向，写最终地址 |
| meta-ai | https://ai.meta.com/blog/ | 400 | 机器请求 400（人工浏览可打开），保留 |
| qwen-blog | https://qwenlm.github.io/blog/ | 200 | Blog / Qwen |
| deepseek-news | https://api-docs.deepseek.com/news/ | 200 | 文档站标题通用，页面含 /news/ 条目 |
| hf-daily-papers | https://huggingface.co/papers | 200 | Daily Papers - Hugging Face |
| arxiv-cs-cl | https://arxiv.org/list/cs.CL/recent | 200 | Computation and Language |
| arxiv-cs-lg | https://arxiv.org/list/cs.LG/recent | 200 | Machine Learning |
| arxiv-cs-dc | https://arxiv.org/list/cs.DC/recent | 200 | Distributed, Parallel, and Cluster Computing |
| import-ai | https://importai.substack.com/archive | 200 | Archive - Import AI |
| latent-space | https://www.latent.space/archive | 200 | 重定向到 latent.space/archive/ |
| lesswrong-curated | https://www.lesswrong.com/recommendations | 200 | /curated 重定向，写最终地址 |
| alignment-forum | https://www.alignmentforum.org/ | 200 | AI Alignment Forum |
| gwern | https://gwern.net/ | 200 | Essays · Gwern.net |
| dan-luu | https://danluu.com/ | 200 |  |
| hillel-wayne | https://www.hillelwayne.com/post/ | 200 | Blog |
| karpathy-youtube | https://www.youtube.com/channel/UCXUPKJO5MZQN11PqgIvyuvQ | 200 | Andrej Karpathy - YouTube |
| stanford-online | https://www.youtube.com/channel/UCBa5G_ESCn8Yd4vw5U-gIcg | 200 | Stanford Online - YouTube |
| gpu-mode | https://www.youtube.com/channel/UCJgIbYl6C5no72a0NUAPcTA | 200 | GPU MODE - YouTube |
| dwarkesh-podcast | https://www.youtube.com/channel/UCXl4i9dYBrFOabk0xGmbkRA | 200 | Dwarkesh Patel - YouTube |
| adam-neely | https://www.youtube.com/channel/UCnkp4xDOwqqJD7sSM3xdUiQ | 200 | Adam Neely - YouTube |

**验收结果**
- `uv run pytest -q`：356 passed；ruff check / format 通过。
- roadmap M12 验收命令在临时目录实际运行（fake LLM，联网），结果：
  - sglang-blog 新增 3 条，日期分别为 2026-11-04 / 10-22 / 10-22；预览解析到 13 条；
  - USENIX Twine 通过 citation_pdf_url 拿到全文 PDF（84885 字符）；
  - 先导入 PagedAttention 的 arXiv 链接，再导入 ACM DOI 链接，显示"已存在"（arXiv API 带了 arxiv:doi）；
  - Dynamo（ACM DOI）只有摘要，被 `sb items incomplete` 列出；
  - schema 为 v9；S2_API_KEY 设置后不回显。

**遗留问题**
- 未带 key 时 S2 经常 429。此时如果先导入 DOI、再导入 arXiv（arXiv API 也没有 doi），无法按标识合并，只会提示"可能重复"。
- html_index 依赖列表页的静态 HTML。
- 一次全量测试中出现过 1 个未复现的失败（之后连续 16 次全绿），疑似与时间相关的测试偶发不稳定，没有定位到具体用例。

## 架构调整 — 材料与个人知识网络优先（2026-11-16，仅文档）

**已完成**
- ADR 0021 记录新方向：主动导入、阅读整理、Obsidian 兼容 wiki 与个人知识网络为主线；订阅和每日推荐保留为辅助能力。
- `docs/design.md` 区分目标架构与 M0–M12 现状，明确统一材料入口、阅读/处理/推荐状态分离、Markdown 事实来源及图谱浏览边界。
- `docs/roadmap.md` 增加未完成的 M13–M15、端到端验收场景、Goal 执行边界与可复用任务正文；README 同步实际 M12 进度及计划。

**范围与验证**
- 只修改文档，不修改应用代码、个人数据或 OMP 审批配置，不启动 Goal。
- 文档链接、milestone 状态与结构由本次静态检查验证；没有重跑应用测试或执行浏览器/Obsidian 验收。M13–M15 均未实施。

**待讨论**
- 图谱交互、材料页组织、关系语义的后续扩展，以及 Agent 检索、prompt 和思考强度等实现细节，未作为既定实现锁定。

## M13 — 统一材料与独立知识整理（2026-11-16）

**实现**
- 在独立 worktree `2ndbrain-material-network` / 分支 `m13-m15-material-network` 实施；验收根目录 `/tmp/secondbrain-m13-m15.mrpmhR`，data/config/.env/LaunchAgents 均隔离。未改真实数据、个人配置或 launchd，未推送或创建 PR。
- schema v10 保留材料 ID 与子表引用，移除强制 manual 信源，增加多来源、原件、完整性及独立阅读/处理状态。PDF、文本、URL、订阅、refetch/complete 共用材料持久化；身份冲突明确拒绝，不按标题强并。
- CLI/Web 可独立导入、阅读、记笔记、整理入 wiki；稳定材料页和共享概念不依赖 L2、digest 或 gained。新概念为陌生/未复习，重复处理不覆盖个人内容。长文逐段整理，成功和失败用量按阶段记账，保守预估受费用上限约束。

**实际验证**
- 相关 15 个测试文件首轮 `190 passed, 3 failed, 1 deselected`；失败为旧页面身份/反馈契约及 textarea 行数断言。更新真实契约、删除布局断言后，三项定向回归 `3 passed`。旧库实测额外发现无信源反馈进入个性化时的 None 拼接错误，修复并新增流水线回归；该回归与 `tests/test_profile.py` 合计 `22 passed`。受影响 Python 文件 `uv run ruff check ...` 通过。
- `m13_smoke.py` 在空信源/fake 环境用 CLI 独立导入本地 PDF、文本和真实博客 URL（Simon Willison 的 “Building Python tools with a one-shot prompt using uv run and Claude Projects”）：3 份材料、7 页 wiki；无 assessments/feedback/digest，仍全部未读，个人笔记经强制重整保留。
- `check_legacy.py` 在真实旧库只读副本上实际完成 v8→v10：3 材料、3 反馈、3 wiki_ingests、12 个 Markdown 文件保留，原字段/ID 和引用不变，外键检查通过；材料及 wiki/source 路由均可打开。迁移副本另用受控订阅入口新增 1 条并经 fake 生成 1 条推荐，修复后的来源缺省路径正常。
- WebKit 浏览器在 `127.0.0.1:8765` 实际导入文本、保存中文笔记、点击整理、进入材料知识页、打开来源/独立笔记和原 PDF；生成后仍为未读，刷新后处理状态为 processed。截图保存在本次运行的工具产物中。

**边界**
- 本阶段知识整理使用 fake，不声称真实模型质量通过；M13 要求的离线流程与旧库迁移已验证。跨端布局、公式和 Obsidian 验收属于 M14，尚未据此标记完成。两个验收脚本在临时目录运行，交付前清理。

## M14 — 知识网络与主入口（2026-11-16，实现与 Web 验收完成；跨端验收未完成）

**实现**
- 首页、主导航调整为材料/网络/导入；推荐移到 `/recommendations`，所有历史日期/筛选调用方同步迁移，无旧 root 推荐兼容壳。CLI 增加 `wiki reindex / show / graph --focus --depth`。
- 图谱、反向链接、lint、渲染共用中文、别名、相对路径和歧义解析；重复文件名使用 vault-relative `.md` ID，外部新增/删除/改链接可重建，代码中的 wikilink 不生成边。全局/局部图、逐步展开、名称定位、详情/来源/反链/返回图谱完整接通。
- 安全 Markdown 白名单渲染，危险 URL/事件属性/原始 HTML 不执行。KaTeX 0.16.22（MIT，来源及哈希见 README）离线渲染公式，`trust:false`；无新增 Python 依赖。
- Obsidian 实测发现独立笔记与材料页同名会错误跳转。改为 `notes/material-<id>-notes.md`，迁移旧文件并更新非代码引用；原字节和用户文字保留，Web/CLI 已验证迁移后笔记可读。

**实际验证**
- 首轮 `uv run pytest -q tests/test_network.py tests/test_graph.py tests/test_wiki_render.py tests/test_network_web.py tests/test_wiki.py tests/test_material_wiki.py tests/test_material_web.py tests/test_web.py tests/test_manual_run.py tests/test_summary.py tests/test_m10.py tests/test_budget.py tests/test_sources_catalog.py tests/test_feedback.py tests/test_ops.py tests/test_longform.py`：`192 passed, 4 failed`。修复旧 raw 链接语义映射及新/旧材料同标题时的旧 paper 关联；更新中文 ID/新首页契约。四个失败项与 renderer 定向复验 `37 passed`。笔记同名修复后的网络/Web/wiki 回归 `21 passed`；代码引用保护定向回归 `1 passed`，相关 `ruff check` 通过。
- 受影响 Python 文件 `ruff check`、两个新增 JavaScript 文件 `node --check` 通过；后续图布局改动由实际浏览器解析与渲染证明。
- 临时 vault 的 CLI `wiki reindex` 得到 14 页/12 条链接；`wiki graph --focus 跨端别名 --depth 1/2` 正确逐层包含节点，`wiki show 中文别名` 可读正文/出链/反链。
- WebKit 实际完成全局图→别名定位→局部 5 节点→从注意力机制展开到 6 节点→正文/来源/反链→回图谱；共享验收概念连接本地论文 PDF 与真实博客 URL。验证重复标题两候选选择、孤立页 1 节点/0 边、筛选空状态、空 vault 引导。1280 桌面与 390 窄屏实际截图覆盖节点/边/长标题、表格/代码/两类公式，窄屏无横向溢出；修复孤立页切换后过度缩放/标签重叠。
- 隔离 Obsidian 1.15.1 确实打开同一临时 vault，阅读模式截图显示中文/别名、MathJax 公式、表格与原样代码，发现了上述同名跳转缺陷。

**未完成条件（M14 仍不标整体完成）**
- 用户报告隔离 Obsidian 实例出现「找不到钥匙串」提示；立即停止实例，没有要求密码、创建/重置钥匙串或更改真实配置，不再使用临时 HOME 启动方式。
- 修复后的 Obsidian 材料跳转重验、原文件、局部/全局图、原生编辑链接→Web 重索引一致性尚未完成。Web/CLI 的 Markdown 外部编辑、反链与链接删除已由回归覆盖，不能代替这部分原生交互验收。按 Goal 约定继续完成可达的 M15，不隐瞒缺口。

## M15 — 论文名智能导入（2026-11-16）

**实现**
- 新增共享 `papers` 服务，CLI `sb paper add / choose` 与 Web `/add` 论文表单共用。完整标题或名称加作者/年份/会议可检索；明确候选自动导入，歧义只选择已保存候选。选择时不重跑查询、不信任客户端 URL；刷新可继续查看同一后台任务。
- 复用 Semantic Scholar/Crossref/arXiv 与现有正文提取，补充 OpenAlex 和 USENIX 官方检索；搜索不调用 LLM。标题不能证明材料身份；已共享公共标识时允许作者缩写/连字符差异，来源原记录仍保留。
- schema v11 保存不可变候选、各次导入结果、来源元数据及 LLM 错误/未知用量。所有正文仍走 M13 材料服务，摘要只作兜底，继续寻找其他已知全文地址；已知 arXiv 版本优先明确重放。CLI/材料详情页展示请求与实际版本和实际地址。

**离线与迁移验证**
- 首轮命令：`uv run pytest -q tests/test_paper_search.py tests/test_paper_surfaces.py tests/test_materials.py tests/test_material_wiki.py tests/test_material_web.py tests/test_paper_import.py tests/test_ops.py tests/test_web.py tests/test_summary.py tests/test_network_web.py tests/test_manual_add.py tests/test_manual_fixes.py`，结果 `151 passed, 8 failed, 1 deselected`。失败来自测试把客户端类型替换成函数、无效 HTML fixture 和摘要必须不含标题的实现断言；修复 fixture/契约后定向 `9 passed`。
- 真实多 provider 元数据的作者缩写导致原本明确的 DOI/arXiv 记录错误呈现歧义；修复仅在标识一致时的名字归一，并验证不同作者/年份/标识仍需选择，定向 `5 passed`。补充短名称+元数据、已选整理意图保留、明确版本优先与失败保留材料；相关定向 `3 passed`、`4 passed`，最终 `uv run pytest -q tests/test_paper_search.py` 得到 `40 passed`。
- `ruff check` 对 M15 受影响 Python 文件通过。覆盖准确匹配、同名歧义、无结果、只有摘要、跨版本/已有材料、候选篡改、身份冲突、安全 URL、实际 wiki 链接、费用拒绝和未知用量错误，不把摘要冒充全文。
- 最终代码在真实旧库的临时副本上完成 v10→v11：4 材料、3 反馈、2 assessments、1 digest、3 wiki_ingests 均保留，外键、7 个知识页及所有旧材料/页面路由和 Markdown 字节检查通过。原真实库仍只读使用，未执行重置。

**真实网络 / 模型 / Web 验收**
- `m15_live.py` 从完整论文名检索 Orca：USENIX 官方 `/conference/osdi22/presentation/yu` 找到 `https://www.usenix.org/system/files/osdi22-yu.pdf`，实际导入 19/19 页、90,213 字符及完整 PDF，材料 #1、未读、`full`。本次未能核实文件修订号，元数据版本为 published，实际修订号保留 unknown，不伪造。
- `uv run sb paper add 'Efficient Memory Management for Large Language Model Serving with PagedAttention' --ingest` 实际解析 DOI `10.1145/3600006.3613165` / arXiv `2309.06180`，自动导入材料 #2。明确版本重放取得 `https://arxiv.org/html/2309.06180v1`，保存请求/实际版本 v1、76,477 字符、`full`；原地址和文件/HTML、提取文本保留。
- `uv run sb paper add 'PagedAttention Kwon 2023'` 及已保存候选的 `sb paper choose` 实际命中同一材料。重复 CLI/Web 提交后仍只有 2 份材料、均未读，无 feedback/digest，外键完整。
- 已有凭据只读取不回显；一次真实 `deepseek-flash` 整理 PagedAttention：预估预留 `$0.359218`，现有上限 `$0.5`，7 次 WIKI_MAP + 1 次 WIKI 成功、0 错误，应用按用量估算 `$0.013557558`（不是账单声明）。未放宽费用上限；生成材料页、共享概念/实体及网络，mastery 不自动提升。
- WebKit 浏览器实际完成论文名提交→后台结果→重复材料 #1；又用带错误作者线索的查询得到候选，刷新后按真实 DOI/arXiv 选择正确候选→仍为材料 #2→未读/版本来源→真实机器整理正文→局部网络（6 节点/11 链接），完整页面与来源均可访问。全局网络 8 节点/13 链接，CLI 同样可查看来源和实际版本。
- Semantic Scholar 曾真实返回 429，已作为 provider 错误持久记录；Crossref/arXiv/USENIX 等可达路径继续完成验收，没有用 fake 候选掩盖网络失败。知识整理同时有离线 fake 与上述一次真实模型证据。

**剩余边界**
- M15 验收通过；M14 的 Obsidian 剩余项目仍未完成，未因 M15 成功而勾选。关于钥匙串，未执行创建、重置或解锁命令；[Electron 官方说明](https://www.electronjs.org/docs/latest/api/safe-storage) macOS safeStorage 依赖 Keychain，Linux 明文后端选项不能保证解决 macOS 问题，因此没有用未确认的参数再次触发用户提示。

## 阅读流程语义调整（2026-11-17，ADR 0022）

**已实现**

- 信源是长期关注的主页；先识别/预览，再确认关注，不自动把文章加入清单。参考目录折叠、可筛选/清除筛选；没有正式配置时默认零关注，首次保存不复制整份 example。既有正式文件按条目维护，保留其他内容和注释。
- 通用添加接受博客/网站 URL、仅保存引用、PDF、文本和论文名，默认进入用户维护的稍后清单。来源预览中主动选择的文章保留信源出处，但仍是手动材料，不进入推荐流水线。
- schema v12 拆出 `reading_list`；加入/移出不要求反馈。CLI `reading list/add/remove/read` 与 Web 共用登记服务；登记外部阅读后移出清单，保存学习笔记和讨论引用并整理知识。讨论不抓取；无正文时支持仅凭明确提交的学习笔记整理，完整性仍为 missing。
- 相同输入复用知识整理，不新增模型调用，也不要求 API key；有改动或显式 force 才重做。费用预估/记录、错误与失败重试保留，失败不删除已读记录、材料或笔记。
- 未读机器草稿与 recorded 正式知识分开，默认图/目录/复习/已知知识排除草稿；旧页面保留 legacy，不据此推断掌握度。页面与 CLI 支持 pin/block/reset 及原因，双向禁止约束在机器落盘和图/反链中执行，个人笔记保留。
- 主导航按信源、阅读列表、知识库、设置与管理组织；旧分析和推荐是辅助入口。本次没有引入 shadcn/ui、React 或整体视觉重设计。

**实际验证**

- 全程在独立 worktree `2ndbrain-material-network`、临时根目录 `/tmp/secondbrain-reading.y3Cpac`；data/config/.env/LaunchAgents 隔离，没有修改真实数据、个人配置或 launchd，没有启动 Obsidian。
- 离线分组覆盖新增 `test_reading_workflow.py`、`test_knowledge_governance.py`、`test_source_discovery.py`、`test_reading_semantics_web.py`，以及受影响的材料、配置、信源、CLI/Web 约定。分组运行中发现的旧约定用例已迁移，并单独通过；最后来源追溯端到端用例 + `tests/test_materials.py` 为 **17 passed**。相关 Python 文件的 Ruff 检查通过；本次未重跑全套测试，不把这些结果表述为全套通过。
- 真实 Web 操作：从 `https://simonwillison.net/` 识别 RSS、确认关注、预览并选择 `Release: llm 0.37.3`；确认队列、材料原文及信源出处；保存示例外部学习笔记/讨论引用并登记。重复登记显示复用/无模型调用；新增只保存引用的网站材料停留在稍后清单，没有请求该网站。
- 真实 DeepSeek：在该临时材料上 force 一次，保留原有 `$0.5` 应用限制，预估 `$0.0372`；一次 `deepseek-flash` WIKI 调用成功，按实际 usage 与配置价格估算 **$0.002735634**，错误为空、usage_known=1。新增 SQLite JSON functions 和依赖升级行为概念，更新材料页。仅是这份短材料的样本，不代表均价或服务商账单承诺。
- 人工约束：网页禁止 material-1 ↔ llm 后，fake 和真实模型重新整理均未恢复该边，个人笔记保持；另用标为“验收示例”的理由固定 llm ↔ sqlite-json-functions，网页图观察到 **4 节点/4 链接**。390px 窄屏阅读列表实际观察，无水平溢出。
- CLI 实跑主页识别预览，前后 `sources.yaml` 字节相同；`sources list` 只有明确关注的一项，`reading list` 仅剩未读引用。切到真实模型后端并移除该进程 API key，再执行 `reading read 1` 仍复用成功，数据库模型调用计数没有增加。
- 旧 v11 验收副本再复制到临时 migration-data，注入 later/clear 历史以检查最新意图后实际升到 v12：4 材料、6 反馈、2 分析、1 digest、3 wiki_ingests 保持；仅最新 later 的 #4 入队，原阅读状态保持。12 个 Markdown 文件哈希一致，4 个材料详情和 7 个知识页均能打开，foreign_key_check 无错误。

**可查看状态与限制**

- 预览服务 `sb-reading-final-preview`：`http://127.0.0.1:8765/`，使用上述临时数据，默认 fake 后端，继续体验不会调用付费模型；其中已有一次真实模型的整理结果。示例笔记/人工关联明确是验收内容，不代表用户已确认的理解。
- 真实网站主页发现实测 RSS；HTML 列表、sitemap、无订阅的手动主页、公网/重定向/体积边界由离线受控测试覆盖，不承诺任意动态或登录账号自动提取。私密 ChatGPT 对话未抓取。
- M14 原生 Obsidian 跳转、资源、图谱与原生编辑联动的剩余验收仍未完成，不改勾选；本次新增的草稿/禁止关联规则也不声称原生 Obsidian 会执行。用户先查看业务结果，再讨论整体 UI 风格。
- 本轮只本地提交，不 push、不创建 PR。

## Web 视觉改版与图谱工作区（2026-11-17）

**实现**

- 按用户确认的布局采用左侧导航、紧凑列表和 shadcn/ui 风格的中性色、细边框、圆角及主次操作；统一材料/信源/设置/画像/历史/知识页面。移动导航支持抽屉、背景遮罩、Escape、焦点回归和焦点约束。
- 亮色、暗色、跟随系统三态主题，默认跟随系统；浏览器本地持久化，跨页/刷新保持，并响应系统变化。图谱同步颜色，不修改个人 settings。
- 阅读列表本页标题/来源搜索，次级操作收进菜单；添加材料四类 tab 分别保留本页草稿，隐藏字段禁用，文件选择在切换后保留。信源参考目录保持临时展开、筛选、清除与关闭。
- 图谱使用画布＋节点 inspector，按类型着色、图例、标签省略/降噪、一跳高亮、别名搜索、来源跳转、全局/局部、逐步展开、缩放/适应/重置。验收发现力布局会把小图挤团，改为连接度对数分层；局部显式改变时排列当前子图，普通筛选/选择/主题不重排，返回全局恢复原位置。
- 参考官方 [Archify](https://github.com/tt-a1i/archify) 与 [Graphify](https://github.com/Graphify-Labs/graphify) 的聚焦、详情和可解释探索，不照搬其语义边，不引入 React、依赖、CDN、MCP 或第二份图数据。

**验证**

- 独立 worktree、既有临时目录 `/tmp/secondbrain-reading.y3Cpac`；没有改真实数据、个人配置或 launchd，没有启动 Obsidian。
- 相关 Web/材料/图谱/信源/论文/阅读语义分组：首轮 50 passed、2 个旧视觉断言失败；移除旧 ✗ 徽标及 table/tr 结构依赖，保留非法 id/HTTP 404 错误与数据库抓取状态验证；两例单独运行 **2 passed**。`ruff check tests/test_sources_web.py` 通过。未重跑全套。
- WebKit 实际验证亮暗与跟随系统、刷新持久化、系统变化和手动选择优先；阅读列表搜索/清空、信源参考目录展开/筛选/清除、四类输入草稿切换。修复后小图含标签包围盒没有交叠；图谱一跳定位与展开、筛选空态、别名定位和知识页跳转通过。
- 390px 窄屏实际遍历 add/sources/wiki/graph/item/materials/ops/profile/history/recommendations，页面宽度均为390、没有整页横向溢出；导航开关、inert 隔离、Escape 和焦点回归通过。
- 另建独立 Markdown 验收 vault：84 页面、160 链接。真实服务渲染全局图并进入 4 节点局部范围，长中文标题、节点类型、别名和 inspector 可操作。此服务验收后已停止，样例未混入主预览知识库。
- Chromium 验证文本材料和本地 PDF 实际新增、仅引用链接新增且不抓取正文，PDF 文件在类型切换后保留；已登记材料再次提交返回303、复用整理且个人笔记保持；drafts=1 在全局/重置后保持。实际浏览器没有应用脚本错误。
- 主要页面最终目视检查发现导航模板的 `path` 变量遮蔽了信源配置路径，已将导航变量限定在局部作用域。新增真实配置位置的回归用例 **1 passed**，浏览器确认显示临时 `config/sources.yaml`，不是页面路由 `/sources`。
- WebKit 截图在部分暗色切换/滚动时出现固定侧栏文字未重绘现象，已报告工具 QA；同一页面 Chromium 实际截图正常。不把截图工具现象当作原生 Obsidian 或全浏览器一致性验证。

**交付与边界**

- 预览继续使用 `http://127.0.0.1:8765/` 的隔离数据与 fake 后端；本轮新增的引用/文本/PDF 均为验收样例，既有真实模型知识页保留。密度验收服务8766已停止。
- 本轮没有更改 CLI/业务接口、数据 schema、AI 费用上限或人工关系语义；M14 原生 Obsidian 未完成验收仍保留。本地提交，不 push、不创建 PR。

## 修复 — 改版后的静态资源版本与缓存

**用户现象与证据**

- 用户在 `127.0.0.1:8765/ops#main-content` 截图中看到无固定侧栏、居中窄内容、旧深色背景及蓝色/胶囊按钮，与新版布局明显不同；这些特征与改版前 CSS 一致。直连同一端口的新浏览器能显示新版。
- 已确认发布缺口：模板仍使用不带版本的 `/static/style.css` 等资源 URL，服务未设置 Cache-Control。这允许浏览器/代理沿用旧资源。用户浏览器缓存未能直接读取，因此“该端具体命中了哪一层缓存”仍是推断，不声称已直接检查；没有证据据此判定 React/HTMX 不兼容或端口映射错误。

**修复**

- 全部模板 CSS/JS（包括图谱、KaTeX）统一以 `static_asset` 生成带文件内容摘要的 URL；缓存摘要以 mtime/ctime/大小失效，文件变化自动换地址，不要求每次改样式手动改应用版本。
- HTML 与任务片段 `no-store`，静态文件及304响应 `no-cache`，保留 ETag 条件请求。不清用户缓存、不改主题偏好、业务数据、个人配置或 launchd，不迁移 React、不增加依赖。
- 已将原隔离预览替换为 `sb-reading-cache-preview`，仍使用 `/tmp/secondbrain-reading.y3Cpac` 的 data/config/empty.env/LaunchAgents 和 fake 后端，端口仍为8765。

**验证与边界**

- 新增3个回归：已缓存 CSS 内容变更后无需重启即生成新地址（覆盖大小/mtime保持不变）；未变文件条件请求304仍带缓存策略；HTML与任务状态不存储。与相关 Web/网络测试分组首轮31 passed，仅一个旧硬编码 script URL 断言失败；删除该实现/文案断言，保留推荐预算和本地 vendored 文件行为验证，原用例单独通过。相关 Python Ruff 检查通过，未跑全套。
- 实际浏览器打开同一 `/ops`：样式 URL 为 `/static/style.css?v=11d0af502091a27d`，侧栏计算定位 fixed；知识页全部7项直接 CSS/JS 资源带版本并返回200/no-cache，图谱正常显示4节点/4链接，无应用脚本错误。
- 给用户的重新进入地址为 `http://127.0.0.1:8765/ops?ui=asset-version#main-content`，query 仅用于绕过旧页面入口缓存。用户自身浏览器恢复情况仍需其查看，不能用本端截图替代用户端验收。仅本地提交，不 push、不创建 PR。

## 开始个人试用前清理演示数据

- 用户授权移除开发填充内容。停服前只读确认：只有已知5份演示材料、4个知识页、4条稍后记录、1个演示信源；笔记与验收文本一致、画像与模板一致，没有用户新增材料或知识页，也没有运行中的预览任务。
- 停服后事务清空隔离库的演示记录及用量，移除演示 wiki/原件/笔记和当前根目录的密度、迁移验收副本；清空临时关注列表，保留默认画像、参考目录、配置模板及空 env。真实数据、个人正式配置、launchd 和源码测试 fixtures 未改。
- 用户明确选择真实 DeepSeek。服务现在为 `sb-personal-preview`，仍在8765；只读解析已有个人密钥并仅注入该预览进程，配置/写 key 仍指向临时 empty.env，不把真实密钥写入仓库、临时文件或日志。现有费用限制不变；本轮未调用模型。
- 浏览器实查：首页三项均为0，知识图谱空态、添加材料默认稍后、真实后端与 key 已设置状态正确，无脚本错误。未再导入任何验收样例；本轮没有代码变更，不重跑测试。用户材料的真实整理质量和本次模型连接留待其主动登记阅读检验。
- 试用入口：`http://127.0.0.1:8765/add?workspace=clean`。导入文件默认不调用模型；登记阅读会把提取正文/学习记录交给 DeepSeek，可能产生费用。
- **从此 `/tmp/secondbrain-reading.y3Cpac/data` 用于用户自己的试用内容，不能再当作纯开发样例清空。** 后续自动测试必须另建临时目录。该位置仍是临时试用存储，用户应保留重要原件；长期使用前需迁到持久化目录。

## 来源统一识别、原位维护与内容领域补齐（ADR 0023）

**完成内容**

- 主页、配置预览与 CLI/Web 共用 FETCHERS；复用已关注和完整参考适配，失败时尝试匹配的不同参考适配但保留原身份，全部失败不降级书签或写配置。网络失败、空结果、手动浏览和拒绝分开。
- 来源 name/ID 分离；按字段编辑、跨进程/线程锁、ID/实际外键/元数据原位迁移及文件/数据库失败补偿。修复不覆盖用户 tags/trust/role/启停/时间窗/主页和已有名称；检查期间采集配置被改则拒绝写旧结果。
- sitemap index 与实际采集共用同源有界展开，保留公网/重定向/体积限制。参考目录隐藏/清空/恢复只影响候选显示，不删关注或适配规则。
- 免费展示匹配目录标签与已有文章主题；显式 cheap 分类最多10条标题摘要，返回领域、内容性质、置信度和真实样本依据，独立缓存，不覆盖手动标签/材料/阅读状态。SOURCE 用量、错误、预算和未知价格保护；未在用户库自动调用分类模型。
- 关注行桌面约64–65px，设置和统计不再单独占一块；空候选不渲染大框。补 CLI repair/edit/analyze/catalog，以及 Web 对应维护、任务状态和证据展示。schema v13 仅追加两张元数据表。

**验证**

- 所有样例和模型测试使用 `/tmp/secondbrain-sources.K79JAB`、fake与离线 fixtures；用户试用库不用于测试。核心首轮145 passed，旧 sitemap 夹具4例因新增公网DNS检查失败，补受控DNS后进入整合。
- 整合分组188 passed、4例失败：一个fake样本缺少其已支持关键词，修正样例；旧目录文案/徽标断言删除；旧幂等用例保留新增0/重复3/记录不增长，删除已与 M13 材料补全路径不符的请求次数假设。本轮没有改 ingest.py。修正项连同新免费主题上下文及 CLI/Web 工作流共8 passed；相关 Python Ruff 通过。未重跑全套。
- 网络只读检查现有9来源全部 ready；HF Papers 主页走 hf_papers API、DeepMind 主页走 RSS，各有50条候选。没有为已知站点另写抓取器，也未重复失败主页来证明用户报告。
- 浏览器在独立副本验证显示名保存、显式fake领域分析及样本、目录清空/恢复仍保留9关注；390px设置展开无整页横向溢出。真实预览重启后只读核对9来源与65px紧凑行、参考标签、分类按钮，无脚本错误。实际模型分类质量尚未验证，不把fake结果当真实分类。

**用户关注保留与交付**

- 更新前确认用户任务未运行；当前仍为9关注、0材料。保存修复前配置副本至隔离验收目录后，仅逐项 apply 已验证修复。9项均 ready，本次实际只补缺失名称，没有重建来源或改采集规则。
- 严格核对ID及顺序、tags/trust/role/enabled/backfill/max_age_days/homepage和既有名称保持；材料/来源记录/阅读列表/反馈/知识整理/评估/笔记与文件哈希、LLM调用记录前后完全一致。没有清理用户来源、材料或个人内容，也没有批量分类费用。
- 当前服务 `sb-sources-personal-preview`：`http://127.0.0.1:8765/sources?update=unified`；仍为用户试用数据及真实DeepSeek进程环境，个人.env只读、临时配置隔离、上限不变。独立8767验收服务已停止。
- 不启动Obsidian、不改launchd、不push或PR；M14原生验收缺口不变。今后该试用目录继续视为用户内容，不可自动清空。

## 独立下载预算、栏目证据与 Qwen Research（ADR 0024）

**实现与取舍**

- 旧800000字节上限来自正文长度×4且最多1MB，已拆为 FetchSettings 独立单响应8MB/累计16MB（解压后），保留8请求/3跳/公网检查；正文窗口仍200000字符。诊断带阶段、去查询值的URL和预算；耗尽为 incomplete，不能当成已证实只能手动浏览。
- sitemap 的HTML响应先明确拒绝，不再按XML报行列号。主页/声明RSS/同源已知RSS提供有限证据，综合RSS和同名分类分别展示，用户确认key后服务端重新发现验证；不自动扩大/缩小栏目。rss_categories 后续真实采集也过滤，scope_note 保存当时依据，现有homepage/身份和人工设置保持。
- OpenAI Research 精选页包含 Product 等发布，而RSS也混合多个分类；同名Research过滤不等价。真实新流程2请求下载1,229,847字节，得到综合与Research两个候选：10个页面URL重合，其中分类Research命中2、另8个属于其他/无分类。页面候选链接还含导航，未核对数量不冒充可靠文章覆盖率。
- Qwen新增公开GET适配：qwen_ai/en-US retrieval与旧research.research-list/en配置；旧60项按官方0.0.91前端53项白名单过滤，再合并新41项，本次94条，排序后预览50。真实2请求4,919,053字节；不执行脚本，不以旧站RSS冒充新列表。真实HTML文章导入走接口，legacy摘要明确区分；未知文章不回退采集SPA壳。

**验证**

- 全部样例在 `/tmp/secondbrain-ingress.1R2RDJ`，fake模型/离线夹具。核心分组233 passed，仅旧“请求预算耗尽=failed”断言失败，更新为 incomplete 与明确request_limit；该项及预算/范围/材料整合等40 passed。相关Ruff通过；未跑全套。
- 浏览器在8768副本实际比较OpenAI宽/窄候选、确认Research过滤并核对保存字段；390px无整页横向溢出。Qwen从输入主页→确认关注→预览→首篇加入阅读列表成功，得到真实 `Qwen4-Max: Your New Teammate Has Arrived` 正文，不是导航页，无脚本错误、无模型调用。独立验收服务已停止。

**用户预览保护**

- 更新前确认无运行任务，用户现有13关注、0材料；没有自动关注OpenAI/Qwen，也没有替用户选择采集范围。
- 只同步两个示例规则/预算模板，正式sources/settings、env、画像保持；数据库所有表和wiki文件哈希基线前后相同。未清理任何用户关注或资料，未触发模型费用。
- 当前服务 `sb-scoped-personal-preview`，同一8765端口与用户试用目录，真实DeepSeek环境仍只在进程中读取密钥；页面只读核对13来源正常。M14原生验收缺口不变，无Obsidian/launchd/push/PR。

## 来源显示排序与独立设置/预览窗口

- 已关注默认最近导入（配置原顺序逆序），支持首字母排序；显示名称回退ID，使用浏览器中文collator，大小写/数字排序，本地保存选择。只改变视图，不写配置顺序或来源时间戳。
- 点击来源名称与右侧设置均打开独立原生dialog，主页跳转只留在右侧。主页识别、关注与参考目录选文预览也进入可关闭窗口，支持Escape/遮罩、焦点回归、预览→设置切换，主体独立滚动；不再撑开整行。删除旧data-disclosure脚本和行内展开样式。
- 预览导入反馈保留在窗口内，关闭不取消后台任务；迟到响应不重开弹窗。保持背景滚动位置，防止原生autofocus及导入状态回填造成列表位移。
- 回答用户Meta Blog提示问题：html_index已解析10条不是失败；范围推断/未抓正文的成功提示改成中性色，手动入口与真正失败分开；关注不等于自动推送。
- 隔离目录 `/tmp/secondbrain-dialogs.f1Ftli`：相关回归 **28 passed**、相关Ruff通过；未跑全套。浏览器实际验证排序发生改变、刷新/保存后的偏好保持、中文/数字名称、名称打开设置、保存、关闭/Escape/焦点回归、预览切设置、导入反馈和390px无横向溢出。受控延迟网络响应回归验证关闭后不重开；真实Meta列表10条成功提示为灰色，无应用脚本错误。
- 修正后实测弹窗前后背景scrollY、列表位置与高度相同，关闭预览后也不回填长结果挤压列表。样例和实际选文仅写隔离测试库；用户预览当前25来源，读取新页面前后正式sources与数据库各表哈希一致。本轮没有业务Python、schema、模型/费用或个人配置变更，没有业务模型调用。
- 原8765服务无需重启，版本化静态资源与HTML已更新。入口 `http://127.0.0.1:8765/sources?update=source-windows`；独立8769验收服务结束后停止。不push/PR、无launchd/Obsidian；M14原生缺口不变。

## 主动输入优先、任务找回与信源视图（ADR 0025）

**实现**

- 清退临时参考目录的 Web/CLI 入口、隐藏/清空/恢复逻辑与目录选文后门。保留既有适配规则、历史表、全部已关注来源；不再为单个网站新增专用适配。现有 `qwen_research` 保留以保护已有配置，不承诺跟进接口变化，通用发现失败时由用户明确保存为手动入口。
- 论文与链接/PDF/文本共用稍后、仅存档、外部已读及学习笔记/讨论引用。候选选择保存并带回这些输入，不自动决定论文版本；已有论文候选从业务库只读恢复，后续选择成功会把旧待选标为历史已选择。
- `data/web_tasks.db` 保存任务、日志和结果；添加页提供紧凑任务入口，`/task-history` 分页列表与可返回的详情。等待选择、未找到、部分失败、失败、中断与成功明确区分；重启将 running 标中断，不重放网络或付费操作。日志默认折叠，完成反馈可关闭而记录仍保留；新表单校验失败不会带出上次完成结果。
- 检查/修复采集配置集中在可关闭原生窗口：只读检查不保存，显式应用才修复已验证字段；关闭不取消后台工作，结果不回填挤压列表。来源支持列表/封面卡片，与排序分别保存浏览器偏好。名称/封面打开设置，主页仍在右侧。
- 封面在设置中按需更新，页面只读本地缓存；优先分享图、其次站点图标、最后首字母，不使用模型或外部代理。共享公网逐跳预检查及有界 Reader，1MiB/响应、2MiB总计、6请求，拒SVG/HTML、类型欺骗和超大尺寸；主页超限仍在剩余预算内尝试favicon。现有DNS预检查不绑定连接IP，不声称抵御DNS rebinding。小图不强行拉伸成模糊封面。

**验证**

- 相关分组：`uv run pytest -q tests/test_paper_surfaces.py tests/test_ops.py tests/test_manual_add.py tests/test_manual_run.py tests/test_material_web.py tests/test_reading_semantics_web.py tests/test_source_visuals.py tests/test_source_workflow_web.py tests/test_sources_web.py tests/test_sources_catalog.py tests/test_html_index.py::test_configured_sglang_homepage_and_peek tests/test_source_discovery.py::test_known_adapter_precedes_homepage_guessing`，首轮 **84 passed、8 failed**。5例新增断言错误地将 `get_ai` 返回的时间/模型元数据当作业务差异，改为检查实际讨论引用；2例旧推荐测试补显式来源夹具并去掉旧文案/表格结构假设，以上 **7 passed**。删除另1例已失效的旧折叠标记/文案测试，不重钉实现。未跑全套。
- 实际浏览器发现有数据库来源记录时封面路由对 `sqlite3.Row` 调 `.get` 导致500；修正并扩展现有HTTP回归覆盖已存来源，单项 **1 passed**。首次更新的隐藏懒加载图片不会发请求，修正为赋值前解除隐藏；真实浏览器再次走首次封面更新，DeepMind图片 **1200×630**、Simon站点图标 **16×16** 均实际加载。相关Python Ruff首轮4项问题修正后，针对修改文件检查通过。
- 隔离副本 `/tmp/secondbrain-inputs.Cpv5Nt` 使用fake模型和8770端口，所有验收写入只发生在副本。从用户业务库只读备份恢复 KVM/ARM、Zap 两个待选任务，详情可重新选择身份/版本，均明确尚未导入；没有替用户选择。四种入口的三态与外部学习记录、候选保留、重启中断/恢复、部分失败和关闭保护由离线回归覆盖。
- 浏览器实际提交一份隔离文本及学习记录，得到材料 #2、正式材料知识页，图谱可定位 **1节点/0边**；服务重启后任务结果和材料链接仍可打开，日志折叠。桌面25来源卡片与390px列表/卡片切换、设置和检查窗口关闭正常；窄屏页面宽390、弹窗宽374，未出现横向溢出，无应用脚本错误。CLI `sb sources --help` 实际启动，已无 catalog 命令。

**部署与保护**

- 重启前只读检查已知论文、导入、整理、运行及全部25关注的分析/修复任务均未运行。新版服务 **`sb-manual-input-personal-preview`** 继续8765与原用户试用目录；DeepSeek密钥仅从原.env只读注入进程，不复制/打印密钥，不改正式个人配置、真实数据或launchd。
- 新版只读页面核对25关注与2个待选论文；重启前后业务库全部15表及既有14份配置/wiki文件哈希保持，仅新增任务记录库。未在用户库导入验收材料、选择候选、更新封面或触发模型费用。原.env和Obsidian均未修改/启动，M14原生验收仍未完成；本轮仅本地提交、不push/PR。

## 权限恢复后的卡片预览、导航与导入修复

- 暂停前仓库读取与三次博客导入同时出现 `EPERM / Operation not permitted`；后者没有日志或结果，不能定位到精确调用栈。用户完整退出 Ghostty 后仓库访问恢复。本轮没有用忽略权限错误、降级引用或自动重试掩盖故障；旧失败任务保持，不替用户重新提交。
- 来源卡片的 `.row-main` / `.row-actions` 后代样式污染了条目内的预览窗口；现限定到来源摘要行的直接子元素。知识库两页的内部导航统一为“知识页面／关系图谱”，不再混入阅读列表或材料库。
- 修正论文摘要回退：DOI 只给标题或较短摘要时，保留已选候选已有的较完整摘要，并在 provenance 标明 `abstract_source=selected_candidate`，仍标 metadata_only，不冒充全文。身份核对、继续寻找已知正文、材料去重和版本记录沿用原流程；增加两个离线回归覆盖无远端摘要与较短远端摘要。

**验证与数据保护**

- `uv run pytest -q tests/test_paper_search.py tests/test_paper_surfaces.py tests/test_network_web.py tests/test_source_visuals.py tests/test_manual_add.py` 首轮 **91 passed、1 failed**；失败是已有首页空态文案断言，删除失效文案断言、保留无digest也能访问材料/网络的契约验证，该用例单独 **1 passed**。相关 Python Ruff 通过，未跑全套。
- 独立 fake 环境实际浏览器：Simon RSS 长标题预览在卡片与列表模式文字区均730px；390px窗口的弹窗宽374、文字区314、主体无横向溢出。关闭/切换来源设置正常，无应用脚本错误。知识页面与图谱的两项导航文字及地址实际一致。
- 从 Web 链接入口添加公开博客 `https://www.anthropic.com/research/components-of-agent-memory`，切页后通过任务详情找回结果，再在阅读列表看到该材料；正文 **21282字符、full、unread**，CLI `sb reading list` 也显示同一条目，**0次模型调用**。这证明权限恢复后的博客→材料→清单链路可用；不将旧失败的精确底层调用伪称已定位。
- 用户的25来源、2份材料及业务库全部表、既有配置/wiki文件哈希保持。没有补写用户KVM正文、替用户选择Zap或触发模型调用。恢复8765服务为 `sb-recovered-personal-preview`，继续使用 `/tmp/secondbrain-reading.y3Cpac`；原.env仅只读提取必要key到进程，未打印/复制密钥、未改launchd或启动Obsidian。M14原生验收缺口不变。

**交接内容归档与清理**

- 删除暂停时写在 `.omp/agent/pending-2ndbrain.md` 与旧会话 `local/source-graph-current-block.md` 的两份交接记录，后续以本文件及仓库设计为准，不在工作目录外继续留独立状态文档。
- 确认无进程占用后清理旧开发目录：`secondbrain-sources.K79JAB`、`secondbrain-ingress.1R2RDJ`、`secondbrain-dialogs.f1Ftli`、`secondbrain-inputs.Cpv5Nt`、`secondbrain-m13-m15.mrpmhR`；本轮 `secondbrain-resume.z2f7nxpr` 也已在验收服务/浏览器结束后清理。**`/tmp/secondbrain-reading.y3Cpac` 是个人试用数据，明确保留，不属于可删除的测试夹具。**
- 保留讨论边界：KVM作者公开PDF `https://www.cs.columbia.edu/~nieh/pubs/asplos2014_kvmarm.pdf` 与Zap会议PDF `https://static.usenix.org/events/osdi02/tech/full_papers/osman/osman.pdf` 已在暂停前核对，但本轮未自动导入。不同DOI/出版载体候选的更清晰呈现、通用公开全文发现、封面自动刷新、CoSE布局与未知同义实体归并仍是讨论方案，本轮没有擅自实施。原图9节点15边分成4/5节点两组，度数3/4被现有对数同心布局放在同层，不能把空间均匀解释为没有实际链接；显式aliases已有，不承诺未知同义自动归并。
- 本轮仅本地提交，不push或创建PR。

## 持久个人工作区、专用采集清退与公开全文（ADR 0026）

**数据迁移**

- 用户表单明确选择 `~/Library/Application Support/SecondBrain`，随后确认暂用该位置，不与源码仓库绑定。确认无运行任务后停服，将临时工作区整体复制；**9份材料、6条阅读清单、25个关注**，原件、wiki、笔记、画像及任务记录一并迁移。原44文件摘要一致，两份SQLite integrity_check正常；库内未发现依赖旧临时根目录的绝对路径。
- 完整迁移前副本集中保存在 `migration-backups/from-temp-20261118-041702`，已逐文件与原目录校验。正式sources仅把 `hf-daily-papers / qwen-research` 转成现有手动主页表示，保持ID、名称、主页、标签、trust/role、启停、时间窗等属性；其他23项逐字段相同。只同步新的sources示例规则，材料/任务数据库及wiki/笔记/原件不改写，不复制原项目.env密钥。
- 恢复服务为 **`sb-persistent-personal-preview`**，继续8765，data/config/env/LaunchAgents均指向持久工作区；DeepSeek与S2必要凭据仍仅从原.env只读注入进程。来源页/阅读列表/历史HTTP200，25关注正常；实际原件HTTP链接与复制文件摘要一致（本次21460字节）。用量记录迁移前后均6条，没有新真实模型调用。
- 完成切换后已删除旧 `/tmp/secondbrain-reading.y3Cpac`。恢复副本明确保留，不当测试垃圾清理；README记录启动覆盖变量和恢复配置注意事项。原项目data、.env、launchd与Obsidian均未修改/启动。

**来源与全文**

- 清除HF Papers/Qwen Research的生产枚举、FETCHERS注册、专用解析、提示词/筛选器引用及废弃夹具；原Qwen旧RSS继续按通用RSS使用。手动主页明确“不自动采集”，这些域名以后仍允许通用RSS/HTML/sitemap发现，不硬禁网站，也不保留旧enum运行别名。arXiv、YouTube保留。
- DOI/arXiv/普通网页、订阅正文与论文候选复用公开获取流程，摘要后继续查明确开放地址及落地页citation PDF。PublicClient逐跳公网/DNS预检查、流式大小/总请求预算、失败地址记忆和跨站凭据隔离；不借登录态、不刷403、不绕验证码或付费墙。诊断URL及reason去查询值；实际正文/摘要的响应单独选择，后续失败不会覆盖实际来源或原件。
- `acquisition`贯通ManualFetched、AddResult、论文结果和provenance，CLI、任务和材料来源详情显示完整度/实际地址/提取方式/版本与尝试原因。全文、部分、摘要、仅引用分开；未知版本不猜，出版商摘要HTML、登录/验证页不算全文。旧历史没有该字段时仍显示原有事实，不伪造补记录。

**验证**

- 分组命令：`uv run pytest -q tests/test_public_fulltext.py tests/test_paper_search.py tests/test_paper_surfaces.py tests/test_paper_import.py tests/test_manual_add.py tests/test_material_web.py tests/test_source_discovery.py tests/test_source_management.py tests/test_source_workflow_web.py tests/test_sources.py tests/test_sources_catalog.py tests/test_source_analysis.py tests/test_ingress_scope.py tests/test_dedupe.py tests/test_m10.py tests/test_ops.py`，首轮 **324 passed、6 failed**。修正arXiv显式版本在通用URL解析时丢失、API多条响应需按请求ID选择的问题，保留错误身份拒绝；夹具补明确v1地址。另3项旧UI类名/文案和密钥长度偶然撞上pytest目录名的断言移除，保留真实筛选、主页链接与密钥不回显契约。6个失败用例单独 **6 passed**；手动来源不发请求用例单独 **1 passed**。相关Ruff问题修正后通过；未跑全套。
- 全部新分支使用 `/tmp/secondbrain-public.imVesw`、fake模型与受控HTTP夹具：浏览器从DOI元数据已有摘要→重定向落地页→标准citation PDF，取得full且实际来源为PDF；被拒绝的DOI回退摘要、403尝试可展开，来源仍是提供摘要的元数据响应，不是失败地址。论文名入口复用同一材料，材料来源详情一致。HF设置只显示五种有效获取方式，手动主页勾选。
- 桌面与390px浏览器实查；发现结果里的长失败URL造成428px横向溢出，复用break-anywhere规则后页面宽恢复390，无应用脚本错误。CLI真实抓取公开Anthropic博客成功，打印full/html和真实内容地址；没有在用户工作区导入验收样例或重试其知乎/KVM/Zap记录。
- 验收服务/浏览器结束后已清除本轮临时目录及脚本。知乎原记录只能证实HTTP403，不能推断必须Cookie；本轮未重试该被拒绝URL。未接通用搜索API、浏览器采集、OCR或视觉解析，不能承诺发现全部作者主页；M14原生Obsidian缺口不变。

**独立worktree说明**

- `2ndbrain-material-network` 是按最初“先建独立worktree”要求创建的隔离分支目录；Git分支创建记录为 `2026-11-16T03:50:10-05:00`。它与主目录共享Git历史，main尚未整合该分支。当前服务仍从该worktree运行代码，个人记录已与它分离；应先整合并切换服务入口，再用git worktree remove清理，不能直接删除或用旧main运行新数据。本轮不merge、不push、不创建PR。

## 可恢复材料管理、手动知识同步与历史批量清理（ADR 0027）

- 用户选择 `review_then_sync`：隐藏已读只整理列表；误导入材料可恢复回收，知识先保留，手动预览后同步。schema v14追加 `material_lifecycle`，仅回收/恢复真实变化增加revision；原阅读状态、来源、清单意图、原件和笔记保留。回收项从清单/自动处理排除，显式模型处理和重复导入要求先恢复，不物理删除。
- 材料存档新增正文完整度、整理状态、可见范围筛选及批量全选、隐藏/取消隐藏、回收/恢复；隐藏全部已读和回收显示确认范围。已读绿色、阅读中蓝色、未读黄色/琥珀色，同时保留文字和圆点。CLI `items manage`、`items hide-read`复用同一服务。
- `/wiki/sync` 与 `sb wiki sync [--apply token]`先只读预览；token覆盖材料、笔记、生命周期及知识文件，变化后必须重新预览。已读正文/笔记更新使用真实增量整理服务和既有批量预算，不自动登记未读。回收/恢复只管理机器页 `material_sync` 元数据：材料页withdrawn，共享概念有剩余来源review、无有效来源unsupported；正式目录/图谱/复习/模型上下文排除withdrawn及unsupported，review保留提示；高级视图保留所有页面。正文、个人笔记、掌握度与人工关系不删除，恢复可同步重新显示。
- 默认索引不再重复显示recorded的“已登记”，内部仍只表示来源登记过阅读、不代表概念掌握。legacy/来源待复核等例外保留；语义召回没有冒充增强，相关页检索仍主要是名称/别名字面匹配，模型看到索引/候选后能判断关系，但不能保证未知同义或跨域关联都被找到。PDF仍建议补原材料，未增加OCR/视觉解析。
- 历史页增加一次收起全部已结束记录的确认操作，跨分页处理，运行中和待选择保留；不删材料/原件/用量，已关闭记录仍能查看。同步页区分当前预览与最近一次任务结果，日志可折叠。

**验证**

- `uv run pytest -q tests/test_material_lifecycle.py tests/test_wiki_sync.py tests/test_material_management_web.py tests/test_materials.py tests/test_material_web.py tests/test_material_wiki.py tests/test_reading_workflow.py tests/test_reading_semantics_web.py tests/test_network.py tests/test_network_web.py tests/test_knowledge_governance.py tests/test_wiki.py tests/test_ops.py tests/test_paper_surfaces.py tests/test_feedback.py` 首轮 **187 passed、1 failed**。失败是旧迁移用例写死schema12，移除实现版本断言，保留跨版本清单意图、原材料/反馈/来源/个人内容保持的验证；该项单独 **1 passed**。相关Ruff修正后通过，未跑全套。
- 新回归涵盖旧库默认active、批量原子性、回收/恢复清单和身份、回收项模型前拒绝、过期预览、多来源及恢复重试、个人内容保持。补充模型整理期间新增有效来源的场景：共享概念仍保留review，变化的生命周期不错误确认。
- 所有操作使用 `/tmp/secondbrain-manage.vdxM3x`、fake后端。实际浏览器验证三种状态颜色（亮/暗）、全选和隐藏全部已读、取消隐藏、回收确认、恢复、正文筛选。回收后同步前图谱仍保留；同步后单个材料页撤下、共享概念review；全部来源回收后正式图0节点，高级图4节点保留withdrawn/unsupported；恢复后正式图4节点。回收/恢复全程知识正文及notes字节摘要保持，未增加模型调用。再显式保存新笔记，预览显示模型费用提示，确认后实际调用既有fake增量整理服务并更新页面；CLI隐藏/取消隐藏及只读预览、token应用通过。
- 390px页面宽390、材料行宽356、标题区298，无横向溢出、无应用脚本错误。浏览器批量清理保留待选择任务；运行中保护及重启持久性由消费者回归覆盖（浏览器的受控运行任务在清理前已自然结束，不将它宣称为运行中保护证明）。

**部署与额外阻断修复**

- 部署检查发现用户一项信源检查：HTTP内存状态已done（只读预览、未改配置），磁盘状态却仍running；服务日志明确 `TypeError: Object of type SourceConfig is not JSON serializable`。根因是信源检查任务返回的discovery含富类型对象。Web任务边界现在只保存检查摘要，丢弃无需持久化的完整discovery，不使用default=str隐藏错误。新增跨重启完成记录及批量清理回归，与来源工作流/重启不重试合计 **7 passed**；Ruff通过。旧未确认完整保存记录保留日志，按重启恢复状态提示，不伪造丢失的预览结果、不自动重跑。
- 按服务实际状态确认无执行中任务后停服，完整备份到 `~/Library/Application Support/SecondBrain/migration-backups/before-material-management-20261118-133940`：92文件摘要一致，两份SQLite完整性正常。业务库13→14仅新增生命周期表，所有旧表记录逐项一致，生命周期行0；所有知识正文、raw和notes字节保持，只重新生成派生index以去掉冗余标签。
- 新服务 **`sb-managed-personal-preview`** 继续8765及既有持久工作区，必要key仍只读注入进程，不改原.env、launchd或启动Obsidian。材料/回收区/知识页/同步预览/历史/高级图谱均HTTP200；默认9份材料、清单6条、生命周期0行、用量15条，与升级前一致。本轮没有自动隐藏、回收、清理用户历史或调用真实模型。
- 验收服务/浏览器关闭后，隔离目录、脚本和临时截图已清理；持久数据与明确命名的升级前备份保留。M14原生验收缺口保持，仅本地提交，不merge/push/PR。

## PDF 书目身份、Zap 归并与课程论文（ADR 0028）

**实现与验证**

- PDF物理首页布局提取题名、作者和出版信息，跳过封面、机构、脚注及垃圾Info；HTML保留逐条citation作者，低质量标题可回退可见标题。arXiv API失败可读官方abs的标准citation元数据；不加单站规则或OCR。预印本年与出版年分开，明确出版年冲突不放松。论文名候选保留共同公共标识及原provider记录；实际下载与本地全文复用都校验书目并保存所选标识，不将未知文件版本改称出版版本。
- schema v15追加旧ID映射与归并记录。`items merge 主ID 重复ID`先给检查点，应用保留原件、反馈、笔记和历史机器正文（含CRLF）；不同非空笔记或过期检查点拒绝。主材料pending并递增revision，旧ID链接跳转、修改请求409；同步不复活旧页。提交后重建派生索引，失败明确“归并已提交，请reindex”，不声称回滚。材料列表与详情显示论文/文档和书目依据，多作者摘要紧凑显示，完整名单仍在详情。
- `uv run pytest -q tests/test_material_management_web.py tests/test_wiki_sync.py tests/test_material_lifecycle.py tests/test_m10.py` **69 passed**。书目/导入分组（`test_bibliographic_identity / test_paper_search / test_paper_surfaces / test_public_fulltext / test_paper_import / test_manual_add / test_materials / test_material_web`）首轮 **161 passed、1 failed**；失败为显式v3请求的旧夹具只有无版本HTML地址，补真实v3响应后该项 **1 passed**。随后标识绑定、出版/预印本日期、已有正文/版本保持与归并的定向 **7 passed**；OpenAlex明确arXiv地址提取 **2 passed**。相关Python Ruff问题逐项修正后通过，未跑全套。
- 真实公开响应下载后在隔离库回放，初次40格为22待选择、6仅摘要、4冲突、8导入，不是20/20自动成功；保留初次与修复后的定向结果。修正PDF作者提取、所选ID未绑定、预印本/出版年混用、OpenAlex丢失明确arXiv标识等根因。无共同标识的真实姓名差异、错误作者或不同出版记录仍不自动合并。
- 隔离个人副本实际CLI预览/应用8←10，Zap保留主ID8并从摘要补成90843字符全文、旧10保留，模型用量24条不变。实际浏览器1280/390验证书目、旧链接跳转与历史页提示；真实库上线后材料27项、清单8项可见，无应用脚本错误。TPU多作者行从桌面241px收敛到87px，窄屏页面宽390无横溢，详情仍保留Daniel Killebrew。

**课程逐篇结果**

用户声明前18篇已读，最后两篇稍后读。以下“标题入口”是缓存公开响应的双顺序回放及必要候选选择，不是20篇在线全provider可用性测量；未缓存响应显式失败，不据此推断公网不可得。S2/arXiv标题API/USENIX搜索没有完整缓存，Crossref/OpenAlex缓存为前5条，不能声称测到运行时前8条全量结果。KVM/Zap使用已存原件快照，不伪造本次HTTP200；原课程前4个HTTP地址的跳转可用性未测，使用已核实HTTPS地址。

| 材料ID | 课程条目 | 标题入口的实际边界 |
|---|---|---|
| 11 | An Evaluation of the Ninth SOSP Submissions | 1983原文与1988再版待选择；候选正文未缓存。按可见原件人工补全书目，不套1988 DOI |
| 12 | The Task of the Referee | 多候选/缓存摘要；人工核对原文姓名、1990版权与Crossref记录，明确补入DOI |
| 2 | KVM/ARM | 多DOI；选择正确ASPLOS标识后同ID/全文，冲突候选不覆盖 |
| 8 | Zap | 多DOI；选定身份可同ID/全文，不把不同DOI静默当同一出版记录 |
| 13 | Borg | 本次候选仅摘要；原课程PDF403，另取官方作者档案全文；不宣称标题能发现所有作者主页 |
| 14 | Twine | 无共同公共ID的真实作者姓名差异仍拒绝自动合并；主要PDF可导入 |
| 15 | Google File System | 多出版候选，候选正文地址未缓存；主要PDF可导入 |
| 16 | Bigtable | 多候选/缓存摘要，部分身份冲突；主要PDF可导入 |
| 17 | Dynamo | 正确候选同ID/全文，绑定所选ID后不同DOI不能再次静默复用 |
| 18 | Spanner | 多候选，候选正文未缓存；主要PDF可导入 |
| 19 | Scaling Memcache | 候选仅摘要，所指正文未缓存；USENIX PDF可导入 |
| 20 | TAO | 候选仅摘要/姓名差异；USENIX PDF可导入，不放宽无ID匹配 |
| 21 | TPU | 原PDF比官方abs多列Daniel Killebrew，严格URL导入拒绝作者冲突；人工核对官方PDF响应/摘要与原件后选原PDF，保留两份作者记录 |
| 22 | NVIDIA Volta | 自动同ID，默认30页使初次正文partial；本批次单独解析全部66页后为全文，不改个人配置 |
| 23 | Megatron-LM | 修正OpenAlex丢失真实arXiv标识后，双顺序自动同ID/全文 |
| 24 | ZeRO | 双顺序自动同ID/全文 |
| 25 | Orca | 待候选选择；已下载USENIX原PDF，不冒称标题入口自动通过 |
| 26 | PagedAttention | 双顺序自动同ID/全文 |
| 27 | Speculative Decoding | 双顺序自动同ID/全文；保留2022预印本年与2023出版年 |
| 28 | DiffKV | 课程项目404且题名/全部作者有误；独立官方arXiv候选选择后同ID/全文，使用正式题名和作者 |

**真实工作区交付**

- 本轮起始10条物理材料、24条用量，只有1项等待候选选择，无执行中任务。停服完整备份到 `migration-backups/before-paper-identity-20261118-181637`：98文件摘要一致，两份SQLite完整性正常。个人配置、原件和笔记旧文件共25份在归并与课程导入后摘要仍一致；不清理已有25个关注或旧任务记录。
- 在隔离副本验证后应用真实Zap归并，再通过统一材料持久化入口导入课程20份全文：保留KVM主ID2、Zap主ID8，新增18份；18已读移出清单，Speculative Decoding#27和DiffKV#28未读加入清单，原6条稍后阅读保留。最终28条物理记录含1条历史映射，默认27份材料、8条清单，SQLite完整性正常，用量仍24条。
- 两篇HTML书目和TPU原PDF是显式人工复核，不混入自动识别成功率。Volta66页超过默认30页，本批次按已知最大页数66解析（上界100），只改变该批运行参数。full表示提取未触发页数限制，不保证图片/公式/OCR理解；本轮不进行批量LLM整理。已读新材料及补全Zap仍可在 `/wiki/sync` 预览费用与变更后显式整理，不假称新知识图谱已全部生成。
- 原件与文本位于持久wiki/resources，结果位于 `data/course-import-results.json`、`data/material-merge-result.json`。初次/定向矩阵、最终交付书目、人工核对与公开HTML/元数据响应集中归档到 `data/import-audits/course-20261118/`；其中临时stage路径仅为历史诊断，不是运行依赖。
- 恢复服务 **`sb-bibliographic-personal-preview`**，继续8765与原持久工作区；必要key仅从原.env只读注入进程。CLI `sb reading list` 与实际浏览器均看到新增两篇及原6条，未触发付费调用。M14原生Obsidian缺口不变，不启动Obsidian，不改launchd，不push/PR。
- 实际 `/wiki/sync` 只读预览列出17份需增量整理的已读材料，并显示费用提示；没有点击付费同步。独立8771验收服务、验收浏览器已关闭，课程临时目录、脚本及本轮截图已清理；持久资料、升级前备份与导入证据保留。仅本地提交，不merge/push/PR。

## 可管理知识工作区与按需重整（ADR 0029）

**交付**

- 资料身份与知识展示分离：`classify_material`使用可信书目/来源判断论文、文章与网页、视频、其他资料，`Page.kind`允许人工覆盖；概念/实体保留。`wiki reindex`补旧机器资料页类别与确切机器块，不复制旧paper、不改路径。正常页面、来源和导入结果用标题，不显示材料数字；内部身份/归属标记保留。
- 清退复习模块、CLI/routes、概念预算、掌握度画像提案及推荐/上下文作用，同步schema/prompt/fake/配置模板/消费者测试。旧个人画像原文及YAML未知字段保留，兴趣与优先级继续使用；相关知识不等于已掌握。
- 管理覆盖阅读清单批量移出、现有材料回收恢复、任务单个/批量/全部真实删除、知识页搜索/分类/回收恢复及反链影响、明确删除信源。运行/待选任务保护，删除完成任务不删材料/用量，会话独立保留；持久删除标记防止重启从论文业务历史复活旧任务。知识回收页从图谱（含drafts）、上下文、批处理及同步排除，拒绝创建同身份替身；批量文件冲突明确已处理/未处理范围。
- 持久单页会话支持生成/继续/切页与重启恢复/采用/版本回退；采用后仍可继续同会话。临时语境不改画像，只替换可确认AI整理区，人工正文/个人笔记/来源/人工关系保留；并发页面变化拒绝采用。会话可删除，版本可显式清空，生成中保护，用量账单独立保留。模型上下文取保存的original_text而非处理窗口，明确完整性/截断，临时语境可召回未连接但名称/别名命中的现有页。
- 显式正文/PDF不请求原URL，仍走统一去重/补全。失败任务转补救表单，原链接预填；补充区自动展开，切到文件/文本仍保留原链接。没有Cookie、重刷403或知乎专用抓取。手动正文不再被错误描述成仅有引用/摘要。
- 左导航、三主题与紧凑列表保留；知识列表窄屏使用复选框/正文/操作三列，不将按钮与复选框各占一整行。仅参考TasteSkill的层级/一致性方法，未安装全局skill、引入React或外部字体。图边仍来自Markdown，concentric仍按连接度布局；语义相似、关系边、社区布局分开讨论，本轮不加embedding。

**回归与实际操作**

- 知识管理/重整/资料/画像/流水线/Web相关32文件分组首轮 **393 passed、25 failed**。修正重整版本提取缺失的`_editable`、CLI残留复习预算变量；新测试改用隔离配置API。旧文案、裸wikilink、无版本静态资源等断言删除或改为真实连接/数据保持契约；旧纯“收起全部历史”用例由真实删除/运行与待选保护覆盖取代。回填测试不再依赖已移除掌握度排序，旧库夹具用当前库构造再还原v11，避免拿新写入口直接操作缺表旧库。失败路径定向 **22 passed、2 failed**，余下旧导航断言和未读概念草稿契约修正后 **2 passed**。未重跑整组或全套。
- 浏览器发现安全Markdown把内部编辑边界显示为文字；只隐藏代码之外的已知自有标记，保留代码示例与HTML净化，渲染组 **34 passed**。相关Python Ruff问题逐项修正后通过；未以允许原始HTML的方式隐藏标记。
- 临时根目录 `secondbrain-governance.w0patovh`：fake数据实际CLI完成start/continue/apply/history/restore/delete-session/clear-history/manage/kind/reindex，原有个人文字保留。浏览器1280px实查分类筛选、回收反链确认/恢复、会话切页恢复、继续与采用后再继续、回退、清单批量移出后材料仍可访问、删除全部任务后会话仍存在、删除信源后5份材料仍保留。
- 受控403失败记录从任务详情进入补救，切文本模式原URL仍启用/保留，粘贴正文后实际得到新增材料及全文manual_text结果，无原站响应地址、不冒充网络下载；补救没有发起站点请求。这里只验证受控403恢复流程，不声称真实知乎403已解决或在线文章已抓取。
- 首次390px列表测到405px横溢，原因是窄屏`.toolbar label`覆盖了屏幕阅读隐藏标签宽度；排除`.sr-only`后页面宽390。紧凑知识行约78px，知识详情/图谱也无横溢；三主题选择与localStorage/解析主题实际一致，无应用脚本错误。
- 独立live-data页实际DeepSeek生成成功，记录估算费用 **$0.0024606**、用量已知；内容区分请求内KV cache与跨请求prefix caching及其边界。生成不改页面，采用后个人文字保留，再回退恢复旧解释。没有对个人知识页发起付费重整，密钥只读注入进程。

**数据保护与部署**

- 确认无执行中任务（保留原待选论文）后停个人服务，完整备份到 `migration-backups/before-knowledge-governance-20261118-232055`：188文件摘要一致，两份SQLite完整性正常。开发操作只写隔离目录，不清理真实阅读、任务、知识页或信源。
- 旧个人库副本先验证分类迁移：页路径、人工关系/个人笔记段、63份旧配置/原件/笔记文件、画像原文和业务库全部表保持。正式仅执行无模型`wiki reindex`及同一迁移：15正式页、29条页面链接，所有业务表摘要与备份一致，29条物理材料、用量24条保持，未改个人配置/原件/笔记/画像或launchd。
- 恢复服务 **`sb-knowledge-workspace-personal-preview`**，继续8765及原持久根目录；真实页面只读核对论文类别已有KVM/ARM与Zap，不再是空Papers。未自动运行批量同步/删除或付费重整；M14原生Obsidian缺口保持，不启动钥匙串提示实例。本轮仅本地提交，不merge/push/PR。
- 部署后首页、论文知识目录、图谱、材料、阅读、添加、任务、信源、兴趣画像及运维页均HTTP200。两个隔离验收服务及浏览器已关闭；本轮手工建立的样本、脚本、个人库副本与临时根目录已删除，持久工作区和明确命名的升级前备份保留。

## M13–M15 整合回主仓库

- `main` 快进到 `1efb9c6`，保留材料网络分支的 17 个提交；后续从主仓库启动。个人持久工作区不迁移、不与两个 worktree 内的旧数据副本合并。
- 主仓库用 fake 后端和临时数据验证：信源、阅读、书目身份、知识工作区、知识同步相关测试 83 项通过；启动 `sb serve` 后首页及 8 个核心入口均返回 HTTP 200。未启动个人预览、未调用真实模型。M14 原生 Obsidian 验收仍待完成。

## M13–M15 发布回归（PR #19）

- 保留 `html_index` 列表页结构化日期优先规则；使用不同正文的测试文章验证两条材料分别入库，正文指纹去重不变。
- 短网页标题有 `og:title` 或 `<h1>` 印证时不再被带站点名称的 `<title>` 覆盖；仍允许从明显的通用标题回退到正文标题。
- 将导入断言迁移到实际入库、身份、正文和 Web 材料链接；RSS 预览验证兜底主页与只读行为，不把预览当作正式采集。
- 修正两个后台任务测试夹具：回调不再误把 `Event.wait()` 的布尔值当任务结果，测试结束前等待线程退出。
- 全量离线测试 906 项通过，3 项 live 测试未运行；线程异常警告按错误处理，未触发。

## M16 — 本地阅读、按批整理与工作区恢复（ADR 0030）

- Web 和 CLI 导入/标记已读不触发整理，不要求笔记。Web 将笔记与讨论引用置于可选区域，本地一起保存，拒绝并保留过期表单；兼容旧 Markdown 笔记路径。已读待整理支持在知识库勾选多项或从详情选单项，先预览后确认。默认不发送独立笔记，费用共享，分项显示结果并复用相同输入；当前批量仍逐份整理，不宣称合并请求或显著降低单篇用量。
- 新增 `sb workspace backup/restore --offline`：在隔离路径核对完整性清单、SQLite、vault 与配置，拒绝覆盖；密钥不随备份迁移。数据库升级测试覆盖崩溃回滚及并发。新 LaunchAgent 固定工作区路径、不复制密钥，区分最近运行状态与已加载；既有调度未修改。
- `.venv/bin/python -m pytest -q -W error::pytest.PytestUnhandledThreadExceptionWarning`：**934 passed，3 deselected**；`.venv/bin/ruff check .` 与 `git diff --check` 通过。Web 使用 TestClient 离线验证，未重新做真实浏览器、原生 Obsidian 或付费模型验收，未操作个人数据或安装调度。Obsidian 兼容不阻塞独立 Web 使用，历史未完成项保留。

## 已读快捷捕获与导入补救（ADR 0031）

- 首页「我读完了」支持单链接、含唯一链接的分享文案、PDF、正文和显式论文名。用户授权后先固化导入与登记，再整理已取得的全文或部分正文；仅摘要或无正文不调模型。论文歧义由持久任务恢复，普通导入及伪造字段不获得快捷整理授权。费用上限、后端或模型变化需重新确认。
- URL 获取失败可保留已读引用及获取原因；之后补正文或 PDF 不访问失败站点，复用材料 ID。重复捕获同一已保存链接避免重复抓取和新增假来源。整理中断、模型错误和锁冲突保留已读，独立提供整理入口。
- 最终离线全量 **951 passed，3 deselected**，线程异常警告按错误对待；Ruff 与 `git diff --check` 通过。未测试真实站点/付费模型、未修改个人数据。时间回顾、Web 图谱点亮及未来手机/Mac 同步的设计边界记入 ADR，尚未实现。

## 阅读回顾与材料入口（ADR 0031）

- 首页和知识库提供阅读回顾。按本地日期分组展示一周内的已读登记、可用原件、已有知识页摘要和明确引用该材料的知识页。缺少正文或未整理的记录也可回看。回顾没有模型调用，展示当前知识内容，撤销已读后记录不再出现在视图中。
- 通过日期进入原有图谱，高亮材料和有直接来源依据的知识页。原有页面链接与布局规则保持适用。「我读完了」将链接、论文名、PDF、正文作为明确入口，可转到预选已读的普通导入表单，只保存阅读事实。
- 全量离线测试 **952 passed，3 deselected**，线程异常警告按错误对待。Ruff、JavaScript 语法及 diff 检查通过。使用隔离工作区预览，Chrome 的 390px 视口实测未发生横向溢出。

## 简化添加、回顾和知识库（ADR 0031）

- 日常入口收为添加、回顾、知识库。添加支持链接、正文、PDF 与论文名检索；「仅保存」「加入待读」「保存并整理」分别按用户动作执行。显式整理可在阅读前编入知识库，只有用户登记才改变阅读事实。
- 整理结果列出新增和更新的知识页及可用摘录。SQLite v16 保存最近一次整理的变动，首页与回顾可复用；旧记录保留其涉及的页面。批量导入、信源、任务与知识库维护仍可在设置或管理视图使用。
- 全量离线回归 **953 passed，3 deselected**。Ruff、JavaScript 语法与 Git diff 检查通过。临时预览工作区升级至 v16，SQLite 快速检查通过；Chrome 验证了导航、首页与回顾的入口及 390px 布局。模型验证使用 `fake`。

## 知识库排版与 ChatGPT 套餐接入（ADR 0032）

- 普通浏览模式按单列展示知识页，管理模式保留复选框和操作列。Chrome 桌面验证标题列由 18px 恢复至 950px。390px 视口下普通和管理两种模式无横向溢出。
- 本机设置可独立连接 ChatGPT、选择账号和模型，并显式启用为 Web 材料整理后端。连接和额度用量独立于 DeepSeek。账户凭据保存在受保护的本机文件中，不进备份。
- 全量离线回归 **957 passed，3 deselected**，Ruff 与 Git diff 检查通过。在本机预览验证了官方授权跳转、无效 state 及取消返回路径。签名校验、令牌替换、模型目录和 Responses 结束事件使用模拟验证，真实 ChatGPT 账号授权与推理待用户完成首次连接。

## 任务记录、整理结果与主题

- 页面内的任务摘要与独立详情使用不同的轮询视图。日志只在详情折叠展示，详情单独列出新建知识页、更新知识页和处理材料。任务记录按本机日期分组，任务、关联材料、开始时间分列。复选框和批量删除在管理视图，提交后仍需确认。
- 浅色采用柔和浅灰，深色背景改为暖石墨色 `#262522`，标题、表面和边框用明度分层，强调色用低饱和暖色。参考 [Anthropic 品牌色](https://github.com/anthropics/skills/blob/main/skills/brand-guidelines/SKILL.md)。
- Chrome 核对 12 个常用页面的浅深主题、1280px 与 390px 视口，未见横向溢出。另验证整理详情的响应式分区、日志折叠和批量操作到确认页。全量离线回归 **957 passed，3 deselected**，Ruff、JavaScript 语法和 Git diff 检查通过。

## 控件切换时的布局稳定性

- 周次切换保留前后周按钮位置，已读和待读页签使用同高度页头。任务管理预留计数宽度。图谱状态栏固定行数，信源弹窗以顶部为锚，加载提示和结果留在内容区。
- Chrome 从同一服务复现并复测 390px、480px、768px、1280px 下的交互。阅读回顾、任务勾选、材料勾选、图谱聚焦、导入方式、信源列表与预览、手机侧栏的被测控件均未超过 1px 位移。信源预览使用模拟响应。全量离线回归 **957 passed，3 deselected**。

## 主题整理回顾与相关材料

- 阅读回顾按实际整理日期显示主题更新、摘录、整理材料和同主题旧读。阅读日期仍用于下方的已读时间线。可以从回顾进入现有增量整理预览，由用户确认后写入 Wiki。
- SQLite v17 为实际整理追加历史，并带入旧库已保存的最近一次详细变更。材料详情用正式 Wiki 主题解释「相关材料」的关联依据，图谱继续从页面链接生成。
- 本机预览副本从 v16 升级，保留 2 条现存整理记录，完整性检查通过，周回顾可见 4 个主题。Chrome 在 390px 和 1280px 的亮暗主题下验证主题和材料的跳转、整理入口及页面无横向溢出。含旧读链路的浏览器验证使用单独的示例数据。

## 工作区导航与亮暗主题

- 阅读列表、回顾、知识库和信源各有侧栏入口，添加材料通过侧栏按钮或手机工具栏打开。添加页使用公共内容边距，输入区保留 660px 宽度上限。
- 回顾沿用一个选定周，分别显示概念变更或按日期排列的已读材料，去掉重叠的上周快捷项。知识库与图谱共用两个页签，回顾中的当日图谱和主题来源仍可直接打开。
- 亮暗主题采用中性灰与蓝色强调。Chrome 在 390、480、768、1280 和 1800px 复测主标题对齐、页签切换、周次和日期控件，以及亮暗主题下的控件位置。

## 材料阅读入口与按日回顾

- 待读标题直达原站或本地内容，材料回顾和存档优先打开可见知识页。材料详情从「更多」进入，显示笔记、讨论引用和相关材料，导入记录与管理操作折叠。保存的正文和 PDF 按需打开。
- 两种回顾共用日期和内容布局。概念视图按整理日期分组，同一主题在不同天有更新时分别显示，引用材料可直达阅读入口。
- 本机预览检查了两种回顾、阅读列表、材料存档、详情、保存正文和图谱。Playwright 在 390、768、1280px 的隔离工作区验证了日期布局、正文入口、折叠菜单和笔记保存。全量回归 960 项通过，3 项未运行。

## 页面入口收束

- 添加页承接批量链接、仅保存引用和失败补救，旧添加模板移除，旧地址跳转到相应的新版界面。历史任务与论文候选可以从任务记录继续。
- 材料存档作为阅读列表页签；从回顾打开知识变更预览时保留选定周。设置页提供任务记录和推荐、学习偏好入口。
- Playwright 在 390px 和 1280px 各检查了 12 个页面，并在隔离工作区完成批量仅存链接、预填原链接补全文和返回指定回顾周。全量回归 961 项通过，3 项未运行，Ruff 和 JavaScript 语法检查通过。

## 本机菜单栏 App 与工作区切换

- Swift/AppKit 构建本机签名的 `Second Brain.app`。App 启动原 Web 服务，菜单提供打开、启停和日志入口，并用子进程实例标识核对健康状态。
- 停止临时预览后整体备份和校验恢复。预览工作区切到正式目录，旧目录与两份快照单独保存。迁移后正式库完整性检查通过，包含 34 份材料。
- 隔离副本及安装版均通过健康检查。确认正式端口由已安装 App 启动，首页、阅读列表、回顾和图谱均可访问。菜单栏辅助功能检查超时。Python 回归 962 项通过，3 项未运行。

- App 包含神经元星云主图标，构建时生成多尺寸 ICNS。菜单栏使用适配系统明暗的双半球图形，以实心星、空心星、圆环和感叹号表示运行、过渡、停止和异常。

## M17 第一块 — 主题层与带理由的边（ADR 0033）

- 新增 `topic` 页面类型（`pages/topics/`）。归属写在成员页 frontmatter `topics: ["[[slug]]"]`，兼容裸 slug；主题页正文标记之间的成员清单按类别分组派生，标记外文字不变、内容未变不写文件。`set_topics` 校验后只改 frontmatter；`sb wiki reindex` 与 Web 重新索引也重建成员清单。
- CLI：`sb wiki topic create / set / clear / list`。体检新增无效主题归属，以及已有主题时未归入主题的提示（不计入问题数）。
- 图谱边带 `kind`（`topic` / `link`）与从「关联依据」小节解析的 `reasons`，节点带 `topics`；人工 block 的关系与归属不出边。Web 图例与类别筛选加入主题，节点详情的相连页面下显示理由，主题归属边用虚线。
- 主题不是可手选的资料类别；ingest 拒绝 `type: topic` 与对主题页的 update，单页重整拒绝主题页。
- 验证：新增 `tests/test_topics.py`（16 项），更新 4 个测试文件中边格式的精确断言。全量离线回归 977 passed、1 failed、3 deselected；失败项 `tests/test_longform.py::test_web_deep_button_and_endpoint` 在未改动的 main 上同样失败，与本块无关。Ruff、`node --check`、`git diff --check` 通过。未做浏览器与 Obsidian 验收。
- 未做：全库关联整理（模型提案、人工确认后写入）与知识地图显示；回收、恢复或材料同步后主题页成员清单需重新索引才更新。

## M17 第二块 — 全库关联整理与单篇整理的多页共同维护（ADR 0033）

- 收尾第一块：回收 / 恢复、人工关系、材料同步、单篇整理、类别修改与登记阅读后，经 `topics.rebuild_derived` 同时重建主题成员清单与 index。Web 主题页隐藏「按语境重整」。`web/app.py` 的 `_topic_pages` 改名为 `_knowledge_pages`。
- 全库关联整理：`wiki/organize.py`、提示词 `wiki_organize.md`、`OrganizePlan` 宽容解析。预览调用一次 strong 模型，只发送页面目录和人工关系，不发送正文与个人笔记；超过 `wiki.organize_max_chars`（默认 60000）或预估超过 `run.max_cost_usd` 时拒绝。提案带 vault 指纹持久化在 `data/wiki_organize/`，可查看、删除；写入时追加主题归属，把带理由的链接写入「机器关联」，跳过人工禁止、已有边和无效条目，逐页 hash 冲突单独报告；疑似重复只展示。CLI `sb wiki organize`（`--show / --apply --all|--topics|--links / --delete / --list / --yes`），Web `/wiki/organize`（后台任务生成提案、逐项勾选、写入、删除）。
- 单篇整理：输入增加已有主题；`PageCreate.topics`、`PageUpdate.set_topics`（只追加已有主题）、`add_links` 可带 `reasons`；提示词改为鼓励共同维护多个已有页面（通常不超过 10–15 个更新），保留原有个人笔记、人工关系与证据约束。`wiki.related_pages` 示例默认值 5 → 12。fake 后端覆盖新字段与 organize 输出。
- 验证：新增 `tests/test_organize.py`（15 项）。全量离线回归 992 passed、1 failed、3 deselected；失败项为 main 上已有的 `tests/test_longform.py::test_web_deep_button_and_endpoint`（fixture 发布时间固定为 2026-11-04，运行时用当前时间，超过 `max_age_days: 30` 后被 L0 过滤，与日期有关）。Ruff、`node --check`、`git diff --check` 通过。临时目录 13 页小库用 fake 后端跑通预览 → 写入 → `sb wiki topic list` → `sb wiki lint`。未做浏览器、真实模型与 Obsidian 验收。
- 未做：知识地图、重复页实际合并。

## M17 第三块 — 知识地图、主题 hub 与未读相关性（ADR 0033「显示」）

- 知识地图 `/wiki/map` 成为知识库默认入口（侧栏「知识库」指向它；子导航为地图 / 列表 / 图谱，`/wiki` 列表不变）。每个可见主题一个区块：概念与实体附“被几份材料支持”（≥2 份排前、左侧强调线），资料附阅读状态，相邻主题按共享成员 + 成员间链接计数并跳到对应区块；末尾为未归入主题（超过 30 项默认折叠）。顶部筛选只在浏览器内按标题 / 别名过滤并隐藏空区块。数据来自纯函数 `wiki/atlas.build_atlas`。
- 主题页为 hub：正文前显示「资料 × 概念」矩阵（`atlas.topic_matrix`；语义 `<table>`、`caption`、`scope`，表头吸顶、竖排截断带完整 `title`，容器内横向滚动；实心格为按钮，键盘或触摸选择后在表格下方 `aria-live` 区域显示「资料 × 概念：理由（来自《页面》）」；无可连时只显示一句说明）与「待读」；派生成员清单仍在正文。
- 普通知识页：标题下显示所属主题；相连页面按对方类别（主题 / 概念 / 实体 / 资料）分组，附方向与理由及理由所在页（`atlas.grouped_connections`，复用 `build_graph`）。人工关联、来源材料与个人笔记区域不变。
- 未读相关性：`topics.unread_related` 对阅读列表中未读且无可见材料页的材料做标题 + 摘要的名称字面匹配（最多 3 页及其主题），不调用模型；阅读列表显示「相关知识：… · 主题：…」，无匹配不占位。
- 图谱：主题下拉与「按类别 / 按主题」着色（8 色、浅深两套），图例随之切换，`topic` / `color` 写入 URL；布局与其他交互不变。主题页与地图区块提供「在图谱中查看该主题」。
- 体检：有可见成员的主题页不算孤立；未被人工禁止的主题归属算连接；无可见成员的主题页单独报告“空主题”。
- 测试修正：`tests/test_longform.py` 的 Web 用例改为发布时间相对当前时间（只改测试，不改 L0 规则）；导航标签与侧栏链接的断言随新导航更新（`test_graph.py`、`test_wiki.py`、`test_network_web.py`）。
- 验证：新增 `tests/test_atlas.py`（16 项）。全量离线回归 1009 passed、3 deselected；Ruff、`node --check`、`git diff --check` 通过。在工作区副本上用 fake 后端起服务，390 / 1280 px、浅色 / 深色检查地图、主题页矩阵、普通页、阅读列表与图谱主题筛选 / 着色；无页面级横向溢出，筛选与矩阵键盘访问可用。
- 未做：重复页实际合并。

## M17 第四块 — 分步关联整理与可量化指标（ADR 0033「分步关联整理与指标」）

- `organize.preview` 改为多阶段，仍只生成一份提案，条目结构与写入、CLI、Web 兼容：阶段一主题（提示词收窄为主题内链接，阶段一的 merges 不采用）；阶段一b 新主题成员超过 `wiki.organize_topic_max_members`（默认 20）时拆成 2–3 个子主题，代码校验恰好覆盖；阶段二逐对主题桥接（并发 4），代码硬校验链接两端分属两主题、不重复、无人工禁止，双主题归属只追加；阶段三代码生成重复候选对（上限 40），一次调用逐对判定，附去掉个人笔记的正文节选。新主题 slug 与已有非主题页冲突时代码改名为 `<slug>-topic`（实测中出现过，原来整条主题会在写入时被跳过）。
- 费用：每次提交调用前按“已花费 + 进行中预估 + 本次预估”检查 `run.max_cost_usd`，将超限时停止并把未完成部分记入提案 `skipped`；单次调用失败同样记入，不整份失败。提案记录各阶段调用次数、费用、耗时与被代码校验丢弃的条目。
- 指标：`wiki/organize_metrics.py`（纯函数）；`sb wiki organize --show ID` 末尾打印“当前 → 全部写入后预期”，`sb wiki organize --metrics` 只看当前。
- 验证：`tests/test_organize.py` 新增 14 项（拆分、桥接校验、费用截断、调用失败、重复候选与判定、指标、CLI、slug 改名）。全量离线回归通过；Ruff 通过。在正式库只读副本上用 deepseek-flash 跑 6 次（前 3 次为初版桥接提示词，后 3 次调整桥接提示词并加入 slug 改名），写入其中一份后体检 0 项，写入后的实际指标与预期一致。
- 实测结论：主题超大问题消失（最大主题 13–22 页，未触发拆分）；写入后含主题边连通团由 9 降到 5，仍未连成一片；跨主题桥接很稀疏（每次 0–10 条，三次间重合低）；重复候选 23–30 对，模型全部判为不重复。
- 未做：重复页实际合并；桥接稀疏的进一步处理需另行讨论。

## M17 第五块 — 全库星图与页面局部图

- 全库图 `/wiki/graph` 改为 Canvas 2D 自绘的「星空 / 神经元」星图（重写 `static/wiki_graph.js`，不再加载 Cytoscape，未新增依赖）：深色夜空底 + 两层视差星尘；节点为预渲染径向渐变光点（`lighter` 叠加，无逐帧 `shadowBlur`），半径按 degree，主题页最大最亮；默认按主题着色、可切换按类别；同色两端的边用该色，否则用中性星光色，主题归属边更淡；每个主题成员分布处一团极淡星云。自写力导向布局（d3-force 公式，>500 节点斥力用网格质心近似），以页面路径为种子，首帧前同步预跑约 120 ms。收敛后缓慢漂移（振幅 1.6 世界单位，周期约 60–100 s）、呼吸（亮度 ±16%、半径 ±5%，周期约 4–9 s）与少量沿边脉冲（同时最多为链接数的 3.5%，2–28 个；悬停时沿相连边各发一枚），稳定后约 30 fps；`prefers-reduced-motion` 时静止，页面隐藏或画布出视口时停止循环。
- 交互：滚轮 / 双指缩放、拖拽平移、缩放按钮（百分比以「适应视图」为 100%）；悬停点亮节点、直接邻居与相连边并显示标题提示；标签阈值：≥90% 主题名，≥220% 加 degree 前 15% 的枢纽页，≥380% 全部（均按避让过滤）。保留 inspector、搜索定位、类别筛选、主题高亮、`focus` / `topic` / `color`（默认改为按主题，`color=kind` 切回按类别）/ `drafts=1` / `day`（材料实线光环、引用知识页虚线光环）。去掉标签模式下拉、「全局概览」与「展开直接邻居」；「以此为中心」改为跳到该页 `#local-graph`。
- 页面局部图：知识页在「相连页面」之前新增「局部图」区块（`static/wiki_local_graph.js`，复用 vendored Cytoscape）；1 跳 / 2 跳切换，>60 节点按跳数与 degree 截断并提示；径向布局、标签朝外，节点 >24 时画布加高；页面链接 / 带理由链接 / 主题归属分别用细线 / 强调色线 / 虚线，非相邻层的旁支边画淡；悬停连线浮出理由，点击连线固定到下方 `aria-live` 行；点击节点打开页面。回收页不显示。
- 验证：`tests/test_graph.py` 新增星图 / 局部图标记断言；全量离线回归与 Ruff、`node --check` 通过。在工作区副本（100 页、304 条边）上用 fake 后端起服务，1280 / 390 px、浅色 / 深色检查星图（含悬停、focus、主题高亮、按类别、回顾光环）与主题页、高 degree 概念页、材料页局部图（含 2 跳与连线理由提示）。合成 2000 节点 / 5573 边数据（浏览器拦截 graph.json）在本机 headless Chrome、1280×900、DPR 2 下：布局阶段每帧脚本耗时 p50 约 12 ms，稳定后每次绘制 p50 约 1.2 ms，rAF 无超过 16.8 ms 的间隔；局部图 2 跳截断提示正常。
- 未做：真实 GPU 合成开销未单独测量（headless 数字只含主线程脚本时间）；星图节点不可拖拽。
- 渲染原型（ADR 0033「全库星图的渲染原型与 vendored 3d-force-graph」）：渲染层抽成可替换接口，`?render=gl` 为手写 WebGL2 + bloom（修正高亮节点偏白，保留主题色），`?render=3d` 为基于 vendored 3d-force-graph 1.80.3（MIT，内置 three.js r187，`static/3d-force-graph/`，1.49 MB）的三维星系：缓慢自转、拖拽旋转、滚轮缩放、按主题着色的发光节点与星云、远处星尘、主题名常驻并按远近淡出，悬停 / 点击 / 主题筛选 / `focus` 与二维版一致；`prefers-reduced-motion` 时不自转、布局静默收敛，页面隐藏或出视口时暂停。默认仍是 Canvas。验证：`tests/test_graph.py` 增加按需加载与 vendored 文件断言；有头 Chrome（Apple M4，硬件 GPU）、1280×900、DPR 2 下，真实库（102 节点）与合成 2000 节点 / 5573 边的 gl 与 3d 均约 60 fps；WebGL 禁用时两者都回退到 Canvas。
- 默认渲染改为三维（用户比较后决定：全库星图以视觉为主，实用性交给页面局部图；二维辉光版辉光太散、刺眼，保留为 `?render=gl`，不再打磨）。三维版修正：布局收敛期间相机每帧平滑适应（去掉每 30 tick 一次的推拉）；缩放百分比显示真实值（以容纳全部节点的距离为 100%）；拾取按屏幕距离与远近综合；空闲（布局已停、不自转、无动画、相机静止）时停止渲染循环，指针 / 滚轮 / 筛选 / 定位唤醒；自转在 60 s 无指针活动后停止，指针回到星图时恢复；光点放大约 20%，悬停时相连边加亮加粗；状态栏提示改为「拖拽旋转」。未加 bloom。验证：`tests/test_graph.py` 改为断言默认加载三维、`canvas` / `gl` 不加载三维库；有头 Chrome 默认页、悬停、主题筛选、WebGL 禁用回退、390 px 截图；空闲时 rAF 回调从 60 次/s 降到 0（减少动画模式约 1 s 后，正常模式 60 s 自转结束后），指针回到星图恢复 60 次/s；首帧约 430–590 ms（含 graph.json）。

## M17 — 关联整理的证据桥接（ADR 0033「证据桥接」）

- 桥接阶段加入“代码找证据、模型做判定”：`organize.bridge_candidates`（纯函数）在分属不同主题、无直接链接、未被人工禁止的页面对中找证据——一方正文（去掉个人笔记）提到另一方标题 / 别名（≥3 字符，ASCII 名称按词边界，全小写单词别名视为太通用），或两页共享来源且至少一方是概念 / 实体；按强度排序，每对主题最多 8 个、总数最多 150 个，超出记入 `skipped`。有候选的主题对各调用一次 `wiki_organize_evidence.md` 逐对判定并给出基于证据的一句理由。原有目录桥接保留；链接带 `stage` / `origins`（`bridge_catalog` / `bridge_evidence`），两路重合时合并、用证据版理由。提案新增 `bridge_candidates` 与 `evidence_pairs`。
- `--show` 打印链接来源计数、证据候选与判定、无候选的主题对；`organize_metrics` 新增 `link_origins`、`compare_links`（多份提案链接的并集、交集、两两 Jaccard）。Web 说明与 CLI 预估如实写明证据判定会发送去掉个人笔记的正文提及片段。
- 验证：`tests/test_organize.py` 新增 3 项（候选生成、证据判定与目录桥接合并、链接比较）；全量离线回归与 Ruff 通过。在正式库只读副本上用 deepseek-flash 跑 3 次（另有 1 次阶段一输出被截断整份失败，与本改动无关，重跑）：证据候选 6 / 15 / 8 个，判为链接 5 / 8 / 6 条，三次证据桥接并集 8、交集 5；目录桥接 1 / 3 / 3 条、三次无交集；每次 $0.04–0.05、140–165 秒。写入第三份后体检 0 项，含主题边连通团 9 → 4（[41, 31, 18, 12]），跨主题链接 18。
- 结论与遗留：证据桥接稳定得多，但候选很少——36–45 对主题中 33–42 对没有任何正文证据，连通团仍未连成一片。之后修正：别名括号内的限定词（如 `chunk（GFS）` 的 `GFS`）不再单独作为名称（标题括号内容照旧）。阶段一输出截断的诊断见下条。
- 阶段一截断诊断：deepseek-flash 的 reasoning token 计入 max_tokens；同一输入两次直调（上限 16384）分别为 reasoning 16384 / 正文 0（截断）与 reasoning 12216 / 正文约 1566 token。正文 JSON 只有约 4.8k 字符，膨胀来自逐条核对邻居与链接的推理过程，随页面数增长；以往 9 次成功调用全部是首次 8192 截断后第二次才成功。处理方案待定，未改代码。
- 阶段一收窄与主题内链接（ADR 0033「阶段一收窄与主题内链接」）：阶段一只划分主题与成员，payload 每页只给已有链接数量；新增“主题内链接”阶段（成员 ≥3 的主题各一次，并发 4，代码校验两端都是该主题成员）；关联整理各阶段以 `max_tokens_cap` 起步（只在 organize 内替换 settings，其他功能不变）；阶段一失败的报错写明阶段、用量与上限，不自动重试。`tests/test_organize.py` 新增 3 项并按新阶段调整既有用例；全量离线回归与 Ruff 通过。在干净只读副本上用 deepseek-flash 跑 3 次：阶段一 completion（含 reasoning）5756 / 5128 / 7040 token，均一次成功（此前 13987–17631 且首轮全部截断，另有一次整份失败），阶段一耗时 21–31 秒（此前 58–78 秒）；主题内链接 25 / 23 / 24 条，三次交集 9、两两 Jaccard 0.31–0.53（此前阶段一链接交集 3、0.10–0.30）；主题 8 / 11 / 11 个、阶段一最大主题 20 / 20 / 17、未归属 0；三次之间同主题页面对的 Jaccard 0.71–0.73，低于此前的 0.77–0.81；总调用 41 / 73 / 74 次，$0.051–0.069，130–162 秒。
- 不预设形状（ADR 0033「不预设形状」）：删除超大主题拆分与 `wiki.organize_topic_max_members`；提示词去掉数量 / 形状指引，改为说明用途；砍掉目录桥接；双主题归属改为证据驱动（与另一主题 ≥2 个不同成员有通过的证据桥接才成为候选，再由模型判定）；`--samples N`（Web 可选 1–3）独立生成 N 份并合并，成员归属、链接、双主题归属、疑似重复记录支持度，未在全部样本中出现的标“不稳定”；`organize_metrics.outliers` 离群“待看”清单（Tukey 围栏与结构事实，只报告）；资源上限的超出（候选数、共同来源、片段 / 节选截断、人工关系提示上限）全部记入 `skipped`。`tests/test_organize.py` 删除拆分与目录桥接用例，新增证据驱动归属、人工禁止归属、支持度、离群、资源上限记录等用例；全量离线回归与 Ruff 通过。在干净只读副本上用 deepseek-flash：三次 `--samples 1` 每次 15–20 次调用、$0.023–0.028、59–105 秒（第七块为 41–74 次、$0.051–0.069、130–162 秒）；主题 9 / 11 / 11 个，最大 16 / 23 / 16，未归属 0；主题内链接三次交集 11 / 并集 53；证据桥接交集 5 / 并集 9；双主题归属候选每次 3 个，通过 0 / 0 / 1；三次之间同主题页面对 Jaccard 0.61–0.66（第七块 0.71–0.73）。`--samples 3` 一次 48 次调用、$0.072、143 秒：成员归属 3/3 78、2/3 12、1/3 5；链接 3/3 22、2/3 13、1/3 12。写入其中主题与 46 条链接后体检 0 项。

## M17 第九块 — 库内检索（ADR 0034）

- 新模块 `wiki/search.py`：SQLite FTS5（`porter unicode61`），索引在数据目录 `wiki_search.db`（派生，删除后自动重建，版本不符丢弃重建，不动 `brain.db`）；索引可见页的标题、别名、摘要、正文（去掉私人小节与 HTML 注释）；每次检索前按内容哈希增量同步。中文逐字插空格 + 短语查询（trigram 查不到两字词与 KV，弃用）。结果按 FTS rank；字面提及合并为一个来源，未被检索命中的字面页排在直接命中之后；再从已纳入页沿主题与「关联依据」链接扩展一步；来源标记 直接命中 / 字面提及 / 主题扩展 / 链接扩展；总数受 `wiki.related_pages` 约束，各来源未纳入数量记录并显示。
- 单篇整理：先 cheap 调用生成检索词（`WIKI_QUERY`，`wiki_search_terms.md`，`SearchTerms`；库空时不调用），再检索；`related_pages` 每项新增 `summary` / `match` / `snippet`；费用预检加上检索词调用与检索结果的保守预留；任务输出打印“参考已有页”来源统计。`sb wiki search <词>`（`--rebuild`、`--limit`）只读、不调用模型。
- 小改：`sb wiki organize --metrics` 在尚无主题时把“未归入主题”汇总为一条（数量 + 5 个示例）；`organize._wiki` 改为公开的 `organize.load_wiki`。
- 测试：新增 `tests/test_search.py`（9 项：中英文与别名、私人小节与标记不入索引、改动后结果更新与重建、主题 / 链接扩展与来源、截断计数、fake 检索词、单篇整理接入与记账、CLI、无主题指标汇总）。既有用例因多了一次检索词调用调整：`test_chatgpt_plan.py` 的 mock 按 schema 返回，`test_reading_workflow.py` 批内去重的调用数 +1。全量离线回归 1040 passed、3 deselected；Ruff 通过。
- 实测（正式库只读副本，deepseek-flash，7 份跨领域材料）：检索词调用每份 $0.0004–0.0028、2.6–17 秒，检索 <0.1 秒。旧字面候选 55 个中 22 个是子串误命中或同名异义；新结果去掉了其中 20 个，另丢了 4 个真相关 / 弱相关页；新增 53 页中相关 23、弱相关 11、无关 19（多义通用检索词引入）。两次生成的检索词 Jaccard 0.26–0.52，最终结果 Jaccard 0.41–1.00。直接命中通常 30–58 页，12 个名额被占满，主题 / 链接扩展几乎排不进去（见 ADR 0034）。
- 未做：增量关联整理接入检索；Web 检索入口；单页重整与阅读列表“相关知识”仍用字面匹配。

## M17 第九块修订 — 检索召回 + 模型判定（ADR 0034「修订」）

- 字面提及改为英文 / 数字按词边界、首字符之后含大写字母的缩写区分大小写（`store.name_pattern` / `mention_span`，organize 证据匹配共用）；`tao` 不再命中作者名，`tpu` 不再命中 output。
- 新模块 `wiki/related.py`：检索（直接命中 + 字面提及）只负责召回，cheap 模型逐页判定相关与否并给一句理由（`WIKI_RELATED`，`wiki_related_judge.md`，`RelatedVerdicts`）；候选按检索顺序受 `wiki.related_judge_chars`（默认 20000）字符预算约束，通过的页面超过 `wiki.related_pages` 按顺序截断，两项超出数都记录并在任务输出中显示；只从通过的页面沿主题 / 关联依据扩展一步并再判定一次。字面候选附 `material_mention`（名称在材料全文中的上下文）。库空时不发起任何检索调用；片段与摘要不再重复。
- 测试：`tests/test_search.py` 增至 14 项（判定过滤与扩展起点、预算与上限计数、库空不调用、词边界与大小写、字面候选的上下文、单篇整理调用顺序与记账）。
- 实测（正式库只读副本，7 份材料各跑两次）：每份 2–3 次 cheap 调用、$0.0014–0.0070、7–43 秒；新增页中无关页基本为 0；相对旧字面方法只丢了 Borg→Chubby / Paxos 两个弱相关页；两次运行最终结果 Jaccard 5 份 1.00、1 份 0.90、1 份 0.71。主题扩展在有主题的副本上触发于 4 份材料（共 33 个扩展候选），全部被判否。

## M17 第十块 — 单篇整理与批次关联维护分层（ADR 0035）

- 单篇整理收窄：不再接收主题列表，`creates[].topics` / `set_topics` 被拒绝（原因指向批次维护），`add_links` 丢弃理由，新正文中的「关联依据 / 机器关联」小节改名「相关页面」；已有归属与关联依据不改动。提示词与 fake 同步。
- 待关联状态 `wiki/maintenance.py`：数据目录 `wiki_maintenance.json`（派生，记录每页维护时的内容哈希，个人笔记不计）；写入 / 驳回提案后范围内页面与写入改动过的页面记为已维护；文件丢失或损坏时全部待关联，批次维护拒绝并提示全库重整或 `--mark-maintained`。批量整理结束时打印“有 N 页待关联”。
- 批次维护 `organize.preview(batch=True)` / `sb wiki organize --batch` / Web“生成批次维护提案”：归入已有主题（新 stage `WIKI_ORGANIZE_ASSIGN`）→ 未归属页新主题建议（`WIKI_ORGANIZE_BATCH_TOPICS`）→ 含本批页面的主题内链接（`focus`）→ 涉及本批页面的跨主题证据（双向提及 + 标题 / 别名检索命中，证据类型 `search`）与双主题归属 → 涉及本批页面的重复判定；离群提示只列本批相关。新增 `--dismiss`、`--mark-maintained`，Web `/wiki/organize/dismiss`。全库重整流程不变，提案增加 `mode` / `scope`，写入或驳回后同样更新维护状态。
- 测试：新增 `tests/test_batch_organize.py`（12 项：待关联的新增 / 改动 / 个人笔记不计、状态丢失与损坏的降级、无主题 / 无待关联时拒绝、各阶段只涉及本批页面且不发全库目录、写入后与驳回后的标记、全库重整建立状态、人工 block、检索证据、CLI、Web、批量整理提示）；`tests/test_organize.py` 中两个单篇整理多页维护的用例改为验证收窄后的行为。
- 实测（ws6 的副本 ws8：92 页、10 个主题，deepseek-flash）：
  - **还原测试**：9 个页面，每个主题取 1 页（coding-agents 除外），覆盖概念、实体、资料三类，含一个双主题页 tao、名称多义的 kv-compaction、最小主题里的 prompt-injection。去掉这些页的 topics 和双向带理由的关联（共 34 对），其余页面记为已维护，然后跑批次维护。
    - 主题归属 9/9 与原状态一致，tao 的双主题也恢复了；`--samples 3` 下 10 个归属都是 3/3 支持。
    - 原有的 34 对中，15 对仍有正文普通链接。批次维护不会给已有链接补写理由，所以这 15 对只丢了理由，连通没断。
    - 其余 19 对里，1 份样本恢复了 13 对，另外漏掉 6 对，例如 kv-cache↔kv-compaction、hinted-handoff↔vector-clock。3 份样本合并后恢复了 17 对，只漏 kv-compaction↔vllm 与 Megatron 论文↔ZeRO。
    - 多出的链接：1 份样本 3 条，3 份样本 5 条。相关的有 kv-compaction↔PagedAttention 论文、systolic-array↔roofline；弱相关的是 Dynamo / Spanner 与 TAO 的对照。
    - 原有边全部在主题内，所以没有跨主题证据候选。
  - **费用对比**（同一个库，原全库重整的数字来自 ws6）：

    | 运行 | 调用 | 费用 | 耗时 | prompt tokens |
    |---|---|---|---|---|
    | 批次维护，9 页，1 份样本 | 11 次 | $0.0086 | 22 秒 | 1.8 万（第一步输入 6510 字符） |
    | 批次维护，9 页，3 份样本 | 33 次 | $0.0205 | 53 秒 | 5.4 万 |
    | 全库重整，1 份样本 | 15–20 次 | $0.023–0.028 | 59–105 秒 | 4.7 万（第一步输入 27933 字符） |
    | 全库重整，3 份样本 | 48 次 | $0.0717 | 143 秒 | 15.0 万 |

    批次维护的主题内链接仍会发送整个主题的成员目录，所以输入随主题大小增长。
  - **真实新增**：正式库中 27 份已读材料都已整理，没有已读但未整理的材料。因此在副本上把两篇未读材料 #7 SGLang HiCache 和 #29 context engineering 真实整理了一遍。
    - 整理结果：新建 8 页、更新 4 页，没有写入 topics，也没有写入带理由的边。#29 的检索候选 43 个全部被判否。
    - 整理结束提示“有 4 页待关联”：新页面在登记前是草稿，不计入。登记后为 12 页。
    - 批次维护对这 12 页调用 7 次、$0.0091、40 秒、prompt 1.8 万 tokens。8 个新页面都归入了合理的已有主题。10 条链接中 9 条相关，context-compaction↔kv-cache 这条是正文中的“易混淆对比”。证据判定正确否决了 3 个因 “zero-copy” 误命中 ZeRO 的候选。
    - 写入后待关联页数为 0。
  - 两次批次运行中检索证据（`search`）都没有带来额外候选：命中页要么与本批页面同主题，要么已有提及证据。

## M17 第十一块 — ChatGPT 套餐接入关联整理、CLI 材料整理与知识同步（ADR 0036）

- 小修：关联整理的提及证据改用 `store.py` 的命名匹配规则，缩写按大小写敏感匹配，所以 “zero-copy” 不再命中 ZeRO（`organize._sensitive_names` / `_find_mention`）。
- `wiki_backend: chatgpt` 时，以下入口的全部调用都走套餐，包括检索词、相关性判定这类 cheap 调用：
  - `sb wiki organize`（全库与 `--batch`）。
  - `sb wiki ingest`。
  - `sb wiki sync --apply` 与 Web 同步。
- 失败直接报错，不降级。未连接或凭据缺失时报「ChatGPT 账号未连接或凭据缺失」。
- `sb run` 与其他入口不变。
- Web 中走套餐的关联整理预览和同步只接受本机请求。
- `--model`：只能从当前账号已刷新的模型目录中选。`ChatGPTBackend` 加了 `override`：账号核对不变，模型只放行目录内的。
- 费用口径：套餐下 `cost_usd` 为 0，显示「套餐内」，同时显示调用数和输入 / 输出 token。
- 关联整理预览新增资源上限 `wiki.plan_max_calls`（默认 200），超出的调用记进 `skipped`。
- 提案新增 `billing` 和 token 合计。
- `--show ID --json PATH` 和预览时加 `--json PATH` 可以导出提案（`organize_metrics.export_proposal`）。
- `--compare A --compare B [--json OUT]` 做离线对照（`compare_proposals`）：主题归属与同主题页对的 Jaccard、链接并集与交集（按来源分）、证据判定差异。
- 测试：
  - 新增 `tests/test_chatgpt_wiki.py`，共 13 项，全部离线：替换账号目录和 `ChatGPTBackend.complete_json`，不读取凭据。
  - `tests/test_batch_organize.py` 新增缩写匹配用例。
  - `tests/test_wiki_sync.py` 的 mock 签名改为接受新参数。
- 结果：1071 passed，ruff 通过。
- 遗留：真实的多模型对照尚未运行，由主会话安排。

## M17 第十二块 — 单篇整理去掉扩展判定，批次维护默认 3 份样本

- 单篇整理的相关页只来自检索直接命中和字面候选，经过一次判定后纳入，不再沿主题与链接扩展，也不再做第二次判定。原因：实测 33 个扩展候选全部被判无关，见 ADR 0034「修订二」。
  - `related.select` 只保留一轮判定。
  - 判定提示词删去 `via` 的说明。
  - 费用预检只预留一次判定调用。
  - `search.expand` 仍由只读的 `sb wiki search` 使用，所以保留。
- 批次维护（`sb wiki organize --batch`、Web 批次入口）未指定样本数时默认 3 份；全库重整仍默认 1 份。预估与 `plan_max_calls` 的提示按默认份数显示。理由见 ADR 0035：还原测试中 1 份样本漏 6/19，3 份漏 2/19。
- 测试：
  - `tests/test_search.py`：判定用例改为验证不扩展；单篇整理的调用顺序改为 `WIKI_QUERY → WIKI_RELATED → WIKI`。
  - `tests/test_batch_organize.py`：新增默认样本数用例，CLI 与 Web 批次用例补充默认 3 份的断言。

## M17 第十三块 — 自动关联整理：核对后写入、来源记录与事后撤除（ADR 0037）

- 新增自动模式：`sb wiki organize --auto`（全库）和 `--auto --batch`（批次）。手动提案流程不变。
  - 写入前有三道核对，全部通过才写：
    1. 全部样本一致；
    2. 独立复核：新 stage `WIKI_ORGANIZE_REVIEW`，只给正文和断言，模型须逐字摘出依据；
    3. 代码核对依据原文：规范化空白后做子串匹配。
  - 自动模式默认 3 份样本，显式指定 1 份时拒绝。
  - 新主题只在成员通过核对时创建。通过的成员都属于同一个已有主题时，视为改名或拆分，记为待定。
- 来源记录 `wiki/ledger.py`：数据目录下独立的 `wiki_ledger.db`，有 `runs` 与 `entries` 两张表。
  - 没有记录的条目一律按人写的对待。
  - 文件损坏或版本不符时拒绝运行，不覆盖。
- 事后复核与撤除，在 `wiki/auto_organize.py` 的 `_recheck`：
  - 批次模式只检查依据所在页内容哈希有变化的条目，全库模式检查全部条目。
  - 依据原文仍在：保留。
  - 依据原文不在：重新复核，通过则更新依据，不通过则撤除。
  - 只撤除页面文本与记录一致的条目。被人改过的条目状态改为 human，不动。
  - 撤空的主题页保留并列出。
- 变更记录、撤销与屏蔽：
  - CLI：`--log`、`--run`、`--undo`、`--block`。
  - Web：整理页有变更记录列表，可展开明细，支持整批撤销和逐条屏蔽。屏蔽走 `set_relation(..., "block")`。
- 批量整理材料后自动运行一次批次自动维护：CLI `sb wiki ingest`，Web 批量整理。设置 `wiki.auto_organize_after_ingest`（默认 true）可以关闭。
- 锁：自动运行、撤销、屏蔽都持有 `run_lock`，拿不到时报告并结束，不排队。Web 批量整理在同一把锁内接着运行。
- 测试：
  - 新增 `tests/test_auto_organize.py`，23 项。
  - `tests/test_ops.py` 新增 1 项：自动维护在同一把锁内触发。
  - 结果：pytest 与 ruff 通过，最终数字见本块报告。
- 实测：DeepSeek，个人工作区的本机副本（92 个非主题页，0 个主题），不改正式工作区。

  | 运行 | 调用 | 费用 | 耗时 | 结果 |
  |---|---|---|---|---|
  | 全库自动 | 52 | $0.097 | 160 s | 新建 10 个主题；新增 96 条（83 条归属、13 条链接）；复核拦下 8 条，依据核对拦下 0 条；待定 27 条（样本不一致）；104 条断言分 4 批复核 |
  | 改页后批次自动 | 36 | $0.048 | — | 见下方纠错结果 |
  | 整理 2 份材料后自动触发 | 31 | $0.033 | 90 s | 新增 10 条；待定 10 条；复核拦下 3 条 |

  - lint：0 个错误。
  - 抽查：各主题的成员都合理，13 条链接也都合理。被拦下的条目中，有 2 条（cache-invalidation 相关）可能是误拦。
  - 纠错：
    - 去掉或否定依据后撤除：3 例。
    - 依据被删但复核找到新依据后保留：1 例。
    - 保留依据的改动维持不变：1 例。
    - 人手改过的行状态改为 human，不撤除。
  - 撤销：恢复 96 条，冲突 0。92 个非主题页与基线逐字节一致。剩余差异只有保留下来的 10 个空主题页、`index.md` 与 `log.md`。
- 遗留：
  - 有待定或被拦下条目的页面不记为已维护，所以每次批次维护都会再生成一次。实测连续两次运行后仍有 3 页待关联，待关联页没有清零，每次约 $0.02。
  - 依据可能取自旧流程写入的「关联依据」小节，这部分有循环论证的风险。
  - 复核偏严。

## M17 第十三块修订（13b）— 待定入账、关系小节不作依据、主题对齐（ADR 0037「修订」）

- 待定条目记入 `wiki_ledger.db`（版本 2，新增 `pending` 表，版本 1 原地升级），带当时相关页面的内容哈希。页面有待定条目时也记为已维护；批次模式只在相关页面变化时重新判定，未变的待定直接沿用（归属按页沿用）；全库自动模式全部重新判定。CLI 批次自动维护没有待关联页时不调用模型。
- `RELATION_SECTIONS` 常量（「关联依据」「机器关联」「相关页面」「人工关系」「人工关联」，任意标题层级）由单篇整理改名、关联整理片段提取与自动复核正文共用。
- `topic_support` 改为双向多数对齐，对不齐的成员不算支持，自动模式下成为待定。
- 自动模式与整理后提示不再出现手动提案流程的文字。
- 测试：`tests/test_auto_organize.py` 新增 9 项（共 32 项），`tests/test_organize.py` 改 1 项、新增 1 项。
- 实测：DeepSeek，个人工作区的新本机副本，不改正式工作区。

  | 运行 | 调用 | 费用 | 耗时 | 结果 |
  |---|---|---|---|---|
  | 全库自动 | 63 | $0.189 | 176 s | 6 个主题；新增 75 条（60 归属 / 15 链接）；复核拦下 8 条，依据核对拦下 0 条；待定 65 条（43 归属 / 22 链接） |
  | 整理 2 份材料后自动批次 | 42 | $0.133 | 160 s | 新增 11 条（6 归属 / 5 链接）；待定 42 条（其中 32 条相关页面未变，直接沿用）；拦下 5 条 |
  | 随后空批次 | 0 | $0 | — | 「没有待关联页面…未调用模型」 |

  - 批次后待关联页为 0；lint 0 个错误；未归入主题的页面 32 个。
  - 与第十三块的对比：主题 10 → 6、写入 96 → 75、待定 27 → 65。主要原因是对齐收紧后，样本间主题边界不一致的成员不再算一致；另外，样本间方差本身较大（同样设置的另一次运行为 75 条写入、48 条待定）。
- 遗留：复核偏严（例如 Borg↔Twine、Read-after-write↔Remote marker 可能误拦）；未归入主题的页面增加。

## M17 第十三块修订（13c）— 主题清单与逐页归属解耦（ADR 0037「修订（13c）」）

- 全库自动模式：主题划分只调用一次，只取新主题清单（不采用成员），已有主题全部保留；全部非主题页对着这份固定清单逐页归属 3 次，三次都归入同一主题才算一致，之后照常复核与依据核对。输入超出 `wiki.organize_max_chars` 时按页分批。
- 批次自动维护的新主题步骤同样改为：建议一次取清单，未归属页再逐页归属 3 次。
- 新列出的主题只有在有成员通过全部核对时才创建，不设成员数下限；未创建的列入变更记录「未创建的候选主题」（CLI `--run` 与 Web 都显示）。
- `topic_support` 自动模式不再使用；手动提案流程保留 13b 的版本。
- 测试：`tests/test_auto_organize.py` 新增 6 项（共 38 项），覆盖按固定清单判定一致性、未通过的候选主题不创建、已有主题不被推翻、输入分批、批次新主题解耦；环境替身改为由逐页归属给出成员。
- 实测：DeepSeek，两份个人工作区的新本机副本（92 个非主题页，0 个主题），各跑一次全库自动，不改正式工作区。

  | 运行 | 主题 | 写入（归属 / 链接） | 待定 | 复核拦下 | 依据核对拦下 | 未归入 | 调用 | 费用 | 耗时 |
  |---|---|---|---|---|---|---|---|---|---|
  | ws13a 全库自动 | 9 | 95（92 / 3） | 38（链接样本不一致 24、复核未完成 14） | 6 | 0 | 1 | 49 | $0.227 | 254 s |
  | ws13b 全库自动 | 15 | 97（92 / 5） | 29（归属样本不一致 1，链接样本不一致 16、复核未完成 12） | 3 | 0 | 0 | 79 | $0.206 | 213 s |
  | ws10（13 块） | 10 | 96（83 / 13） | 27 | 8 | 0 | 9 | 52 | $0.097 | 160 s |
  | ws12（13b） | 6 | 75（60 / 15） | 65 | 8 | 0 | 32 | 63 | $0.189 | 176 s |

  - 两次之间：主题粒度不同（9 对 15），但 ws13b 的 283 对同主题页中有 279 对在 ws13a 中也同主题，15 个 ws13b 主题都能对应到 ws13a 的一个主题。归属不一致只有 2 页：Chubby（a 未归入，b 归入 Bigtable 主题）、Eventual consistency（a 归入存储与缓存两个主题，b 只归入 Dynamo 主题）。
  - 未归入：ws13a 只有 Chubby。它在 a 的清单中只能归入「分布式存储系统」，复核以"Chubby 是锁服务，不是存储系统"拦下，属于清单里确实没有合适主题。之后的批次维护为它新建了「分布式协调与锁服务」。
  - 复核未完成 12–14 条：最后一批复核的保守费用预估会超过 `run.max_cost_usd=$0.5`，未调用（实际花费约 $0.2）。这些条目所在页面保持待关联，由下次批次维护处理。
  - ws13a 上整理 2 份材料后自动批次：26 次调用，$0.050，79 s，新增 14 条（8 / 6），新建主题 1 个，待定 3 条，拦下 1 条；随后待关联页为 0，空批次「没有待关联页面…未调用模型」。lint 0 项。

## M17 第十四块 — 所有 LLM 路径统一后端、运行失败提醒与套餐调用上限（ADR 0038）

- `llm.backend` 为唯一开关（`SB_LLM_BACKEND` 优先），`wiki_backend: chatgpt` 是兼容别名，与另一个显式 `llm.backend` 冲突时报错。后端只在 `ops.select_backend` / `llm_destination` / `llm_backend_for` 中构造，`make_backend("chatgpt")` 拒绝。调用点清点见 ADR 0038。
- 失败不降级；套餐下 cheap / strong 用同一个选定模型。
- `run.plan_max_calls`（默认 200）通过 `ops.CallLimit` 约束套餐下的 `sb run`，超出时记为失败。
- `secondbrain/run_alert.py`：`sb run` 因 LLM 原因未完成时写 `run-alert.json`（时间、阶段、原因类别、未完成阶段、是否定时），完整成功后删除。Web 每页顶部显示提醒条，可重跑（已有任务机制与 `run_lock`）或关闭。
- 套餐下会发起 LLM 调用的 Web 路径只接受本机请求。
- 凭据存储、绑定、OAuth 与 scope 不变；launchd 通过现有 `Accounts` 接口取凭据（`SB_ENV_FILE` 已在 plist 中设置）。
- 测试：新增 `tests/test_unified_backend.py`（19 项），`tests/test_source_analysis.py` 新增 1 项；改动 `test_chatgpt_plan`、`test_chatgpt_wiki`、`test_source_analysis`、`test_wiki_rewrite`、`test_profile` 中构造后端的替身位置。
- 未做真实 ChatGPT 请求，未安装或修改 launchd 任务。
