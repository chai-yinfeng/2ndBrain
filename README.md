# Second Brain

个人信源、稍后阅读与知识网络系统。主动关注博客/网站主页、选择值得读的材料，在原站或 ChatGPT 等外部环境阅读后登记，由 AI 增量整理进 Markdown 知识库。支持 URL、网站引用、PDF、文本与论文名；推荐保留为辅助能力。Web 图谱可独立使用，不需要安装 Obsidian。M13/M15 已验收，M14 的原生 Obsidian 可选兼容性验收仍未完成。

架构见 [docs/design.md](docs/design.md)，路线图见 [docs/roadmap.md](docs/roadmap.md)。

## 快速开始

需要 [uv](https://docs.astral.sh/uv/) 与 Python 3.12+。

```bash
uv sync                    # 安装依赖
cp .env.example .env       # 填写 DEEPSEEK_API_KEY（.env 已 gitignore）
uv run sb doctor           # 检查环境与配置
```

可选：在 `config/settings.yaml` 中只写想改的键，程序会把它深合并覆盖在 `settings.example.yaml` 之上（也可以在 Web `/ops` 的"设置"里改模型与后端）。`profile.md` 不存在时使用 example；`sources.yaml` 不存在时表示尚未关注任何信源，example 仅供参考，不自动订阅。

离线开发 / 测试不需要 API key：

```bash
SB_LLM_BACKEND=fake uv run sb doctor
uv run pytest -q
```

## 日常使用

Web 的主导航是「阅读列表、回顾、知识库、信源」，「添加材料」从侧栏顶部或手机工具栏进入。可以贴链接或正文、上传 PDF，或按论文名查找。批量链接和仅保存引用也在同一页。阅读列表可切换待读和材料存档，回顾可按日期查看已读和知识整理。任务记录从设置进入。

本机 Web 的「设置与管理 → ChatGPT 套餐」可接入 OpenAI 官方 Sign in with ChatGPT。点击 Continue with ChatGPT，在浏览器授权使用套餐，然后选择账号、刷新模型并明确选定「用于知识整理」。选择仅用于 Web 的材料整理和批量材料整理；CLI、定时运行、知识同步及旧分析仍使用原配置。额度耗尽、权限不足或会话失效会报错并保留材料，可在同一处重新连接或选回默认后端。使用套餐的请求会发送当前材料和授权范围内的知识内容，套餐用量在 ChatGPT 设置中查询。官方预览接口要求流式调用，DeepSeek 的美元预算不适用于套餐后端。

套餐凭据保存在与运行时 env 文件同目录的 `.secondbrain-chatgpt/`，由本机服务管理，不随工作区备份。恢复到新目录后重新登录。远程部署的接入资格见 [OpenAI 官方说明](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)。

```bash
uv run sb serve                                      # 本地 Web：http://127.0.0.1:8000/
uv run sb sources follow https://example.com/         # 只识别主页并预览，不保存
uv run sb sources follow https://example.com/ --apply # 明确关注，不自动导入文章
uv run sb sources follow https://example.com/research # 查看范围证据与候选 key
uv run sb sources follow https://example.com/research --candidate <key> --apply
uv run sb sources follow https://example.com/ --manual-only --apply # 明确仅保存主页
uv run sb sources repair                            # 检查全部关注，默认不写配置、不调用模型
uv run sb sources repair <source_id> --apply          # 原位修复采集配置，保留关注身份与人工字段
uv run sb sources edit <source_id> --set 'name=我的博客' # 改显示名称；id=新标识会同步迁移引用
uv run sb sources analyze <source_id>                # 显式分析内容领域/性质，可能调用 cheap 模型
uv run sb add https://example.com/post                # 获取正文并加入个人稍后清单
uv run sb add https://example.com/ --reference        # 仅保存网站引用，不请求页面
uv run sb add --pdf paper.pdf --title "论文标题"       # 本地 PDF，同样进入稍后清单
uv run sb add --text-file material.txt                # 文本材料
uv run sb paper add "PagedAttention Kwon 2023"         # 名称检索，无歧义时导入并加入清单
uv run sb paper choose <search_id> <candidate_id>     # 有歧义时明确选择候选
uv run sb reading list                               # 用户维护的稍后阅读清单
uv run sb reading add <item_id>                       # 加入清单，不调用模型
uv run sb reading remove <item_id>                    # 移出清单，保留材料
uv run sb reading read <item_id>                      # 只登记外部阅读；不需要笔记或模型
uv run sb reading read <item_id> --notes-file notes.md # 同时保存可选的本地学习记录
uv run sb reading read <item_id> --discussion-url https://chatgpt.com/c/example
uv run sb paper add "完整论文标题" --read             # 导入时仅登记阅读
uv run sb wiki ingest 12 16 19                        # 显式整理指定材料，默认不发送独立笔记
uv run sb wiki ingest --pending                       # 显式整理全部已读待整理材料
uv run sb items show <item_id>                        # 原文、来源与阅读状态
uv run sb items notes <item_id> --file notes.md        # 仅保存个人笔记，不调用模型
uv run sb items manage hide 1 2                       # 从材料默认列表隐藏，知识不变
uv run sb items manage unhide 1 2                     # 取消隐藏
uv run sb items hide-read                             # 隐藏全部已读，不删除原件
uv run sb items manage trash 1                        # 可恢复回收，知识变更暂不同步
uv run sb items manage restore 1                      # 恢复材料与原清单意图
uv run sb wiki sync                                   # 只读预览来源/正文/笔记变更
uv run sb wiki sync --apply <预览token>                # 显式应用；内容更新才调用模型
uv run sb wiki graph --focus <名称或ID> --depth 2      # 正式知识网络，不包含未读草稿
uv run sb wiki relation <名称或ID> <名称或ID> pin --reason "我的理解与依据"
uv run sb wiki relation <名称或ID> <名称或ID> block --reason "不应直接关联"
uv run sb wiki relation <名称或ID> <名称或ID> reset    # 解除人工约束，不调用模型
uv run sb wiki reindex                               # 外部编辑 Markdown 后重建目录
uv run sb wiki manage trash <稳定路径>                # 先查看反链影响，再加 --yes 回收
uv run sb wiki manage restore <稳定路径>              # 恢复知识页，不删除/重建原件
uv run sb wiki kind <稳定路径> paper                  # 手动归类，其他值见 --help
uv run sb wiki rewrite start <稳定路径> --context "本轮只讨论 ARM 虚拟化语境"
uv run sb wiki rewrite continue <会话ID> "把硬件与软件职责拆开解释"
uv run sb wiki rewrite apply <会话ID>                 # 显式采用草稿，保留旧版本
uv run sb wiki rewrite history <稳定路径>
uv run sb wiki rewrite restore <稳定路径> <版本ID>     # 不调用模型，保留当前版本
uv run sb wiki rewrite delete-session <会话ID>         # 删除会话，不改已采用正文
uv run sb wiki rewrite clear-history <稳定路径> --yes   # 清空回退点，当前正文保留
uv run sb usage --since 7d                            # 模型用量和估算费用
```

登记阅读不要求评价、填写笔记或调用模型。已读材料进入待整理，稍后可选一份或一批显式整理；默认不发送独立学习记录，确实希望整理笔记时可以主动选纳入（CLI：`--include-notes`）。未变化的输入复用既有结果，`--force` 才强制重做。正文不完整时可补正文，或显式依据学习笔记整理；不会冒充原文。讨论链接只本地保存，不自动抓取。按批提交不是将多篇材料合成一次模型调用。

整理可以在阅读前发生。首页的「保存并整理」会把选中的材料编入知识库，保留原有阅读状态。只有明确的已读操作会进入阅读回顾。站点无法获取时保留链接，可随后补正文或 PDF；只有链接或摘要时，首页流程不启动整理。论文有歧义时先请你选，模型失败时材料仍在。

辅助能力仍可显式使用：`sb run --limit 30` / `sb digest show`（过滤和推荐）、`sb summary <id>` / `sb prereq <id>`（分析）、`sb wiki ingest <id>` 或导入的 `--ingest`（未读时生成草稿）、`sb wiki ingest --pending`（重试已登记阅读但未完成整理的材料）。草稿用 `sb wiki graph --drafts` 或 Web 图谱 `?drafts=1` 查看，不进入默认正式网络或相关知识参考；回收页不会被此选项重新显示。

`sb serve` 默认只监听 127.0.0.1（`--host` / `--port` 可改）。

本机持久工作区位于 `~/Library/Application Support/SecondBrain`，包含 `data/brain.db`、`data/web_tasks.db`、`data/wiki`（含原件和笔记）、画像与 `config/`。迁移时先停服并校验完整工作区备份。菜单栏 App 切换前的整体工作区和快照位于旁边的 `SecondBrain Backups/`。

### macOS 菜单栏 App

本机可双击 `~/Applications/Second Brain.app`。App 启动持久工作区的 Web 服务，菜单栏图标会在本机服务通过检查后显示运行状态。菜单可打开网页、启动或停止服务、查看 `Logs/server.log`。退出 App 会停止它启动的服务。

开发时在本仓库执行 `uv sync`，再运行 `./macos/build-app.sh "$HOME/Applications/Second Brain.app"`。构建需要支持 Icon Composer 的 Xcode（26 或更新版本），目标路径须尚未存在。这个本机签名的 App 使用构建时仓库里的 `.venv`，移动仓库后需要重新构建。默认地址是 `http://127.0.0.1:8765/`，App 只控制自己启动的进程。已有独立服务占用端口时，先退出该服务再启动 App。

也可以从终端启动并使用同一个持久目录：

```bash
workspace="$HOME/Library/Application Support/SecondBrain"
SB_DATA_DIR="$workspace/data" SB_CONFIG_DIR="$workspace/config" \
SB_ENV_FILE="$workspace/empty.env" SB_LAUNCH_AGENTS_DIR="$workspace/LaunchAgents" \
uv run sb serve --port 8765
```

凭据沿用启动进程的环境变量，或在 Web 服务配置中设置到该工作区的 env 文件；迁移不会复制原项目 `.env` 的密钥。普通 `uv run sb serve` 不带上述覆盖时仍使用项目默认路径，不会自动切到个人工作区。

### 备份与恢复个人工作区

先停止所有写入（Web、CLI、定时任务和外部编辑器）。在当前个人工作区环境中运行：

```bash
uv run sb workspace backup "$HOME/Documents/secondbrain-backup-2026-11-24" --offline
uv run sb workspace restore "$HOME/Documents/secondbrain-backup-2026-11-24" \
  "$HOME/Documents/secondbrain-restored" --offline
```

目标目录必须不存在，父目录必须已存在。`--offline` 表示你已经停写，不会自动停服。备份包含两份 SQLite（任务库存在时）、知识 vault、原件、笔记与配置，生成完整性清单；恢复会校验并写入新目录，不会切换当前服务或升级数据库。恢复后使用新的 `data/`、`config/` 启动隔离实例核对，密钥与定时配置单独配置。备份仍包含个人资料，请妥善保存。旧 LaunchAgent 不自动修改；新生成的配置固定当前工作区路径，不复制 API key。

M13–M15 的代码已从 `m13-m15-material-network` 整合到 `main`。以后从主仓库启动；个人工作区不随源码移动，也不要把仓库内旧 `data/` 或旧来源配置覆盖到个人工作区。

`migration-backups/from-temp-20261118-041702` 保留迁移前完整副本。恢复前先停服；旧副本的来源配置含已退役类型，恢复data时应保留迁移后的正式sources配置，或先按ADR 0026转换两项类型，不能直接用旧配置启动新版代码。

阅读列表独立存储，不是推荐反馈的别名。加入/移出清单不会产生偏好反馈；登记阅读移出清单并保留材料、笔记及失败记录，失败后可重试。旧库仅把最新仍为“稍后读”的条目迁入清单，不推断其他文章已经吸收。

推荐的历史反馈仍保留在详情页辅助区域，供画像和过滤使用；不再以“有收获”作为知识整理的门槛。按需检索知识，不维护概念掌握度、复习评分或间隔调度；旧文件中的相关字段可留存，但不参与推荐和模型上下文（ADR 0029）。

Web 上的其他页面：

- `/`：添加材料。桌面侧栏顶部和手机工具栏都可以进入；侧栏的四个浏览入口为阅读列表、回顾、知识库、信源。`/materials` 是材料存档，可从阅读列表打开，按阅读、正文完整度、整理状态和可见范围筛选，批量隐藏、回收及恢复。已读绿色、阅读中蓝色、未读黄色/琥珀色，颜色与文字同时保留。隐藏不影响知识；回收不物理删除材料、原件或笔记。
- `/sources`：手动输入主页，优先复用已关注配置和既有适配规则，再做 RSS、HTML 列表、sitemap 通用发现。网络失败、合法空结果和手动浏览明确区分，失败不覆盖已关注配置。关注本身不导入文章、不启动推荐；不再提供临时参考目录。
- 已关注支持最近导入、首字母排序，以及列表／封面卡片切换，偏好保存在浏览器，不改配置顺序。名称和封面打开设置，右侧主页去原站。设置、识别、选文、采集检查与修复都在可关闭窗口中，长结果不挤压列表；关闭不取消后台任务。封面在设置中显式更新，优先网页封面、其次站点图标、最后名称首字母；展示本地安全缓存，不调用模型。
- `/later`：自己维护的稍后清单；可打开原站、登记已读或移出清单。只在想记录自己的理解时进入详情填写笔记或讨论引用。
- 「添加材料」下的「批量导入或仅保存链接」可一次输入多条链接，并选择加入待读、仅存档或登记已读。失败任务的补救链接回到添加页并预填原链接。旧版导入页面的地址会转到新版，历史任务和待选论文仍可在任务记录中继续。
- 从列表的「更多 → 材料详情」查看个人笔记和讨论引用。导入信息、获取尝试和重新抓取在「导入与抓取记录」，保存的正文按需打开。「管理材料」提供单篇整理、补全正文以及原有辅助分析和反馈。「相关材料」列出共享的正式 Wiki 主题。
- `/wiki/reading-review`：顶部切换「按概念看」和「按材料看」，两个视图都把日期列在条目左侧。概念以实际整理日期分组，材料以已读登记日期分组。切换视图保留选定周，翻周保留视图。可以从概念视图预览和确认批量整理。
- `/wiki`：正式知识库、未完成整理的材料及高级视图；默认索引省略重复“已登记”，内部recorded仍仅表示来源登记过阅读，不代表概念已掌握。`/wiki/sync` 先预览再确认材料回收/恢复、已读材料正文或笔记变更；回收/恢复只管理来源状态，内容更新共用增量整理和费用上限，不强制重写整库。`/wiki/graph` 直接浏览图谱；人工关联和笔记保留。
- `/ops`：设置与管理，包含用量、运行方式、API key 状态/配置、模型及画像入口；`/recommendations` 与 `/history` 保留为辅助推荐与历史。
- `/task-history`：“清理已结束历史”一次收起全部页面中已结束记录，运行中与等待选择保留；不是删除材料或用量，“包括已关闭”仍可找回记录。

回收材料后知识先保留。确认同步后，对应自动材料页撤出正式目录；共享概念仍保留，有剩余来源时提示待复核，无有效来源的机器内容在高级视图中保留，不自动删除正文、个人笔记或人工关联。恢复材料后可再次预览并同步恢复。重新索引只更新目录/图谱，不能代替上述内容同步，见ADR 0027。

本轮升级前完整备份保存在个人工作区的 `migration-backups/before-material-management-20261118-133940`。恢复需先停服并整套处理data/wiki/config，不要只覆盖一个数据库，也不要覆盖升级后的新使用记录；部署及保护校验见 `docs/progress.md`。

PDF可补到原材料而不必重建。当前仅本地提取文字层，不保证扫描件、图表和公式完整理解。语义关联也有边界：模型可以判断上下文联系，但当前相关页召回仍主要依赖名称/别名与有长度限制的索引；没有新增向量语义检索，不能保证未知同义词自动归并。

来源的获取方式与内容领域分开：`rss` 读取订阅，`html_index` 提取列表页文章链接，`sitemap` 从网站地图枚举 URL；`arxiv / youtube` 保留平台级入口。Qwen Research 与 HF Papers 的专用采集已清退，原关注可保留为手动主页，不再列出专用获取方式。来源页免费显示匹配的既有规则标签和历史文章主题，并注明依据；“分析领域与性质”才显式采样最多10条标题/摘要并调用 cheap 模型。建议不覆盖手动标签，不读取全文或导入材料；同输入复用缓存，失败保留旧结果，用量和错误记为 `SOURCE`，沿用现有预估费用上限。有限样本分类不等于理解整个网站。

预览提示不都代表失败：`html_index` 已列出候选时，“按路径推断范围、尚未抓正文”只是中性说明；只有 `bookmark` 才表示当前仅有手动入口。关注与预览都不会自动推送或加入阅读清单。

### 下载预算与栏目范围

发现/预览下载预算独立于正文处理长度：`fetch.discovery_response_max_bytes` 默认8MB，`fetch.discovery_total_max_bytes` 默认16MB，按解压后字节计数；`content_max_chars` 仍只控制入库处理窗口。超限显示具体阶段、请求路径和“识别未完成”，不自动放开上限，也不将它解释成网站只能手动浏览。

人类 Research 页面与机器 RSS 可以是不同范围。识别会展示实际 URL 重合、分类、未覆盖/未核对链接，分别提供综合 RSS 和更窄分类候选，由你确认后采用。`rss_categories` 作用于实际后续采集；确认时的 `scope_note` 与主页一起保留。样本证据不是整站/历史等价证明，同站候选不会自动合并身份。

不再为单个网站新增专用采集器：通用发现不能可靠枚举时，可明确保存为手动浏览入口，再逐篇添加材料。原 `qwen_research / hf_papers` 配置在切换前原位迁为手动主页，保持ID、名称和历史，不留旧枚举别名。正文提取和栏目枚举是两种能力，不能从“某篇可读”推导“整站可自动订阅”。决策见 ADR 0026。

### 公开全文与导入结果

取得摘要不代表全文查找结束：现有元数据明确提供的开放PDF/arXiv和公开落地页标准PDF入口会继续尝试；身份不符拒绝合并，无法核实版本时明确标为未知。CLI/Web结果展示全文、部分正文、仅摘要或未取得正文，以及实际选中内容的地址、提取方式、版本和获取尝试。没有接入额外跨站搜索服务，不承诺发现索引之外的全部作者主页。

HTTP 403表示本次请求被拒绝，不能直接推导为必须登录。后台不自动使用浏览器Cookie、不绕验证码或付费墙。可保留链接手动浏览，或显式提供你能正常访问的正文/PDF；仅引用或摘要不会被描述成全文。

显式给出正文或PDF时，例如 `sb add <原链接> --text-file article.txt` 或 `--pdf article.pdf`，原链接仅保存为来源引用，不再请求该站点。失败任务提供对应补救入口；仍通过同一材料身份去重、补全和保存原件，不使用知乎专用抓取规则，也不声称403已被绕过。

直接 PDF 会尝试提取可信题名、作者和出版信息，并在材料详情「书目信息与身份依据」中展示；仅有 PDF 格式而无论文证据时显示「文档」。相同标题不自动归并：公共标识一致，或有证据的题名、完整作者、年份/出版信息一致且本地唯一，才可跨入口补全。书目冲突、不同显式版本仍需核对；扫描件没有新增 OCR 能力。

已经存在的重复材料可先运行 `uv run sb items merge 主ID 重复ID`，核对依据后用输出的 `--apply TOKEN` 应用。保留主 ID、原件、历史、个人笔记和旧知识页；不同非空笔记会拒绝归并。旧材料链接跳转主 ID，旧表单写入返回冲突；知识更新仍先在 `/wiki/sync` 预览，不会自动批量调用模型。此预览可能先恢复上次未完成的归并文件操作，不是绝对无副作用的读取，操作前应备份工作区。参见 ADR 0028。


### 界面与图谱

桌面使用左侧导航，窄屏通过顶部菜单打开导航抽屉。设置与管理页面侧栏的「外观」提供亮色、暗色、跟随系统，默认跟随系统；偏好只存在当前浏览器，不改服务端配置。跟随系统时会立即响应系统配色变化。

阅读列表支持按标题或来源即时搜索，标题进入原文或已保存的本地材料。回顾和材料存档优先打开可见的知识页，再回退到原文或本地原件。回顾进入知识变更预览后，可以返回之前选定的一周。

知识库分为知识页面和图谱。全局图用 Cytoscape CoSE 力导向布局，有页面链接的节点趋向靠近，但屏幕距离不是语义相似度。局部图以选中页为中心，第 1、2… 圈分别表示在已展开子图中沿页面链接最少走 1、2… 跳。点击节点会突出直接关系，右侧显示完整名称、别名、来源和相连页面。选择、类别筛选和主题切换不重排，返回全局恢复初始布局。

图谱采用随主题变化的淡星云背景。全局连线用浅弧，局部连线用直线；两者表示同一份页面链接。标签保持 12 CSS px，无底色；自动模式在远景少显示标签，并跳过会挡住其他标记或标签的文字。长标题可在右侧详情看全。节点标记随缩小降到约 6–10 CSS px，放大最多约 14–22 CSS px。选中节点及直接邻居有光晕。

界面以中性灰分出侧栏、页面和面板的层次，选中项、重点链接和主要操作使用柔和蓝色。亮暗主题共用字号、间距和控件尺寸。 [Apple 暗色设计参考](https://developer.apple.com/design/human-interface-guidelines/dark-mode)

设置中的「任务记录」按本地日期排列。每条记录分别列出任务、关联材料与开始时间。打开任务详情可查看结果和折叠的运行日志。选择「管理记录」可勾选已结束的任务，提交后预览删除范围。

页面的 CSS/JS URL 带内容摘要版本；文件变化后地址自动更新，无需手动清浏览器缓存。HTML 不存储，静态文件可缓存但每次使用需验证更新（未变时返回304）。若旧标签仍显示改版前样式，重新打开页面获取新版 HTML；不需要清除个人设置或浏览器全部数据。


知识整理按当前材料增量进行。可以隔一段时间在阅读回顾里主动发起；后台定时任务仍用于信源和推荐流程。继续受 `run.max_cost_usd`（example 为 $0.5）的调用前预估及已记录用量限制；这不是服务商侧硬性账单上限。预估、实际 token 用量和错误可追踪，未知用量不当成零费用。固定/禁止关联与保存笔记不调用模型。

深读条目（全文时间超过预算 × `deep_read_ratio`）按速读时间（`deep_summary_minutes`，默认 15 分钟）占用每日预算，卡片同时显示全文时间（ADR 0015）。

### 用 Obsidian 打开 wiki（可选）

`data/wiki` 是一个普通的 Markdown 目录，可以直接作为 Obsidian vault 打开：

- 页面在 `pages/{materials,concepts,entities,papers}/`；材料页使用稳定 `material-<id>`，旧 paper 页和链接保留；
- 原文在 `raw/<条目 id>.md`，原文件与各次提取文本在 `resources/`；个人笔记在 `notes/material-<id>-notes.md`，机器整理不覆盖。旧同名笔记自动迁移并更新页面引用，避免 Obsidian 将材料链接打开成笔记；
- `index.md` 与 `log.md` 由 `sb wiki` 维护，请勿手动编辑。

支持在 vault 根目录或其他知识子目录编辑页面；raw/resources/notes/隐藏目录不进入 Web 知识网络。唯一文件名保留原 ID，重复文件名使用 vault-relative `.md` 路径；重复标题/别名必须选择目标，不随机合并。编辑后可执行 `sb wiki reindex` 或点击 Web「从 Markdown 重新索引」。Obsidian 图谱可用 `-path:raw -path:resources -path:notes -file:index -file:log` 隐藏非知识文件。

`human_relations` 是本系统保存在 Markdown frontmatter 中的人工约束；Obsidian 原生图谱不理解“禁止关联”或本系统的草稿过滤。固定关联会写入普通 wikilink，但不承诺两端图完全一致。Obsidian 是闭源应用，并非知识图谱开放协议；本系统的可迁移数据是 Markdown、YAML 与链接。

导入与阅读状态分开。未读时显式整理生成草稿，登记阅读后进入正式网络；旧页面没有状态标记时保留为 legacy，不自动重写。正常知识正文不重复显示机器免责声明和材料编号，来源仍可追溯；只有摘要标为 `abstract`，提取受限标为 `partial`，不会冒充全文。掌握度与间隔复习已退出当前流程。

### 知识页与各列表管理

知识目录按概念、实体、论文、文章与网页、视频、其他资料组织；“材料”仍是后台统一身份，不是与论文并列的兜底。可信书目与来源判断类别，可人工调整；`wiki reindex`同时补齐旧资料页分类，保留路径与正文，不调用模型。

阅读清单可单个/批量移出；材料可隐藏、回收、恢复；知识页可筛选、按类别管理、查看反链影响并回收恢复。信源“删除信源”删除关注配置，保留材料与历史。任务记录可删除已结束历史，运行和待选择受保护，不连带删除导入结果或用量。知识回收不物理删除笔记，图谱和自动整理排除回收项，后续同步不复活。

知识页的上下文重整先生成会话草稿，可继续追问；采用才替换明确的AI整理区，保留个人正文、个人笔记、来源与人工关系，并保存版本可回退。临时语境只属于会话，不改画像；切页后可返回会话，恢复不会自动重发付费请求。会话可以删除，版本历史可以显式清空。无法确认机器归属的手写内容不会被猜测覆盖，来源缺失/摘要/截断会如实提供给模型。生成沿用现有费用与用量记录，不自动修改其他知识页。

### 手动运行与每日自动（ADR 0016）

日常可在「信源」主动选文或从「添加材料」导入。设置中的「推荐与学习偏好」提供推荐结果、推荐历史和画像入口。

若需要辅助推荐，可到 `/ops` 点击「立即运行」，或使用 `uv run sb run`；`--all-time` 抓取不按 max_age_days 截断，但仍受每个信源 fetch_limit 限制。关注信源不会自行启用定时任务。

在两种方式之间切换：

- **Web**：打开 `/ops` 的"运行方式"，点"开启每日自动"（可以填时间，并提示是否落在 DeepSeek 高峰）或"改为手动"。有运行在进行时不允许改为手动，因为卸载会终止它。
- **终端**：`uv run sb schedule install --time 07:00`（每日自动）或 `uv run sb schedule uninstall`（手动），细节见下一节。

是否已安装定时任务就是开关本身，没有额外的配置项。

### 定时运行（macOS launchd）

```bash
uv run sb schedule install --dry-run            # 先看将写入的 plist（默认每天本地 07:00）
uv run sb schedule install --time 07:00         # 写入 ~/Library/LaunchAgents/com.secondbrain.run.plist 并 launchctl load
uv run sb schedule uninstall                    # 卸载
```

时间按本机时区解释，输出会说明换算成 UTC 后是否落在 DeepSeek 高峰时段（UTC 周一至周五 01:00–04:00、06:00–10:00，高峰全价、其余半价）。日志写到 `data/logs/run.log` 与 `run.err.log`。

不用 launchd 时可以用 cron（`crontab -e`），例如每天本地 07:00：

```cron
0 7 * * * cd /path/to/2ndbrain && /opt/homebrew/bin/uv run sb run >> data/logs/run.log 2>> data/logs/run.err.log
```

（cron 的环境变量很少，`uv` 请写绝对路径；`data/logs/` 需事先创建。）

### 第三方前端资源

- `src/secondbrain/web/static/htmx.min.js`：vendored 的 [htmx](https://htmx.org) **2.0.4**，来源 `https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js`，sha256 `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447`（BSD-2-Clause）。
- `src/secondbrain/web/static/cytoscape.min.js`：vendored 的 [Cytoscape.js](https://js.cytoscape.org) **3.34.4**（知识图谱，M7），来源 `https://registry.npmjs.org/cytoscape/-/cytoscape-3.34.4.tgz` 中的 `package/dist/cytoscape.min.js`，sha256 `081591ab735b2b6a3b31a3c60f8f3a3e2fee8c92939e0c7820ad1208571b6cd8`（MIT）。
- `src/secondbrain/web/static/katex/`：vendored [KaTeX](https://katex.org) **0.16.22**（MIT，目录中含 LICENSE），来源 `https://registry.npmjs.org/katex/-/katex-0.16.22.tgz`；仅 JS/CSS 与 CSS 引用的字体。JS sha256 `e8d885505949f3a5f4abdd5dd0d53696bd1371ad26ffbf4f310dcd77c8cdae89`，CSS sha256 `19095127357ed6d29fe0a63a6b000c913a89f7f1963b765dd3715e97c9852e75`。Web 公式启用 `trust:false`，原始 HTML 与危险链接仍被净化。

页面不依赖任何外部 CDN。

## 当前状态

- [x] M0 仓库与骨架：`sb --help`、`sb doctor`、配置示例、文档
- [x] M1 采集层（RSS/Atom、arXiv、HF Daily Papers）：`sb sources list`、`sb fetch`、`sb items list`
- [x] M2 LLM 后端 + 分层过滤 + 分级：`sb run`、`sb digest show`、`sb usage`
- [x] M3 本地 Web UI + 反馈 + 定时运行：`sb serve`、`sb schedule`
- [x] M4 个性化与记忆：反馈 few-shot、`sb profile update`、`sb sources tune`、`/profile`
- [x] M5 视频讲座与长内容：YouTube 字幕、map-reduce 精读、`sb deep`、经典回补
- [x] M6 知识 Wiki 闭环：`sb wiki ingest / lint / due / review`、`/wiki`、到期概念进温故栏、L1 已知知识
- [x] M7 反馈语义与 Web 运维：两组文章反馈、`/later`、`/ops`、`/sources`、后台任务与运行锁、`/wiki/graph`
- [x] M8 深度速读与前置知识：深读按速读时间计入预算、`sb summary`、`sb prereq`、存为概念页
- [x] M9 手动运行与信源产出率：首页"开始今日过滤"、`sb run --all-time`、`/ops` 运行方式开关、速览 / 归档折叠、低产出信源
- [x] M10 筛选、信源主页与运维设置：`?form=&ctype=` 筛选、信源主页链接、`/ops` 设置 API key / 模型 / 测试连接、CSRF 与 Host 校验
- [x] M11 信源手动维护与手动添加文章：信源目录、`sb add`、`/add`、DOI/PDF 兜底
- [x] M12 html_index 与论文导入增强：跨标识去重、正文补全、`sb items incomplete`
- [x] M13 统一材料入口与独立知识整理
- [ ] M14 Wiki 知识网络与浏览主入口
- [x] M15 论文名智能导入

详见 [docs/progress.md](docs/progress.md)。
