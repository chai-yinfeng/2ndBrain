# 0038 — 所有 LLM 路径统一后端、定时运行失败提醒与套餐调用上限

- 状态：已接受；接线与离线测试完成，未发真实 ChatGPT 请求
- 日期：2026-12-06
- 关联：ADR 0032（凭据存储与隔离边界不变）、ADR 0036（本 ADR 取代其中「每日 `sb run` 及其他入口仍用 `llm_backend`」的部分）、ADR 0037

## 背景

ADR 0036 之后，知识整理类入口可以走 ChatGPT 套餐，但每日 `sb run`、`sb add --ingest`、论文导入、深度摘要、前置知识、`lint --llm`、`rewrite`、画像更新和来源分析仍然走 `llm.backend`。同一份设置有两个开关（`llm.backend` 与 `wiki_backend`），用户选了套餐后仍有一部分调用按 token 计费，也不容易看出哪条路径用了哪个后端。

## 决策

### 1. 单一开关

- `llm.backend` 是唯一开关，取值 `deepseek` / `chatgpt` / `fake`；环境变量 `SB_LLM_BACKEND` 仍然优先（`config.llm_backend`）。
- 旧键 `wiki_backend: chatgpt` 读作 `llm.backend: chatgpt` 的兼容别名（`config.configured_llm_backend`），含义不变。用户设置里同时出现 `wiki_backend: chatgpt` 和另一个显式 `llm.backend` 时，`load_settings` 报错并要求只保留其一，不猜。
- Web 设置中「使用 / 设为默认」ChatGPT 改为写 `llm.backend: chatgpt`，并删除 `wiki_backend`；恢复 API 后端时同样删除。
- 后端只在 `ops` 中构造：`ops.select_backend` → `llm_destination`（选后端、账号与模型）+ `llm_backend_for`（构造）。按 API key 计费的后端仍由 `ops._backend` → `make_backend` 构造；`make_backend("chatgpt")` 直接报错，套餐后端只能经 `select_backend` 构造。

### 2. 调用点清点

| 调用点 | 之前 | 之后 |
|---|---|---|
| 每日 `sb run`（L1 / L2 / 回补），Web「运行推荐」、launchd | `llm.backend` | 统一后端 |
| `sb add --ingest`、论文导入、登记已读后的整理（`ops.ingest_items` 默认路径） | `llm.backend` | 统一后端 |
| CLI `sb wiki ingest`、Web 批量 / 单篇整理、`sb wiki sync`、Web 同步 | `wiki_backend` | 统一后端 |
| 关联整理（手动预览、`--batch`、`--auto`，含复核） | `wiki_backend` | 统一后端 |
| 深度摘要、前置知识（CLI `sb deep`、Web `/summary`、`/prereq`、`/deep`） | `llm.backend` | 统一后端 |
| `sb wiki lint --llm` | `llm.backend` | 统一后端 |
| 页面重写 `rewrite`（CLI 与 Web） | `llm.backend` | 统一后端 |
| 画像更新（`sb profile update`、Web `/profile/propose`） | `llm.backend` | 统一后端 |
| 来源分析（`sb sources analyze`、Web `/sources/{id}/analyze`） | `llm.backend` | 统一后端 |
| 连接测试 `ops.ping`（Web 设置页） | `llm.backend` | 统一后端 |

离线测试 `tests/test_unified_backend.py::test_only_ops_constructs_backends` 静态检查：`make_backend(` 只出现在 `ops.py` 与 `llm/base.py`，`ChatGPTBackend(` 只出现在 `ops.py` 与 `web/app.py`（后者是设置页连接测试）。

### 3. 失败不降级，cheap / strong 同一模型

- 任何路径在套餐下失败（账号未连接、凭据缺失、账号或模型变更、额度、请求错误）都直接报出原因，不切换到 DeepSeek。
- 沿用 ADR 0032 / 0036：套餐下一次运行内 cheap 与 strong 都用账号设置选定的模型（或 `--model` 按次指定的模型）。

### 4. `sb run` 的资源上限

- 新增 `run.plan_max_calls`（默认 200）。套餐下 `sb run` 的后端包一层 `ops.CallLimit`：达到上限后不再发出调用，每次拒绝都以 `LLMError` 进入流水线已有的失败处理（条目记为失败、写入 `report.errors`），运行结束时记为「调用数上限」失败并写入提醒，不静默截断。
- 量级（按代码估算）：L1 每 10 条新条目 1 次调用（校验重试最多翻倍）；L2 最多 `top_n`（默认 15）+ 回补 1 条，每条 1 次，长文最多 1 + 20 次 map 调用。日常运行约 15–40 次；首次 `--all-time` 抓取 28 个信源 × 20 条时 L1 约 56–112 次，L2 最坏约 336 次。默认 200 覆盖日常运行，首次全量运行可能触发上限，可按需调大。这是资源边界，不是效果目标。
- DeepSeek 下仍由 `run.max_cost_usd` 约束，不包 `CallLimit`。

### 5. 运行失败提醒

- `sb run`（手动、Web 或 launchd）因 LLM 原因没有完整完成时，写数据目录下的 `run-alert.json`（`secondbrain/run_alert.py`），不改 `brain.db` 表：时间、阶段、原因类别（`quota` 额度 / `account` 账号或凭据 / `limit` 上限 / `llm` 其他模型错误）、原因原文、未完成的阶段、后端，以及是否为定时任务（launchd 环境 `SB_SCHEDULED_RUN`）。
  - 启动时取不到后端（例如账号未连接）：阶段记为「启动」，未完成阶段为全部。
  - 流水线中 L1 / L2 / 回补有失败或 `aborted`：按失败阶段记录。
  - 完整成功一次后删除该文件。
- Web 每个页面顶部显示提醒条：原因、未完成阶段，额度类显示「额度刷新后可手动重跑」，其他显示「处理后可手动重跑」；「重跑」按钮走已有任务机制（`POST /run-alert/rerun` → `tasks.start("run")`，已有运行持有 `run_lock` 时返回 409），「关闭提醒」删除文件。
- DeepSeek 失败同样记录并显示。

### 6. 本机限制

选了套餐时，以下会发起 LLM 调用的 Web 路径只接受本机请求（与 ADR 0032 的 `chatgpt_local` 一致）：`/tasks/run`、`/run-alert/rerun`、`/summary/{id}`、`/prereq/{id}`、`/deep`、`/profile/propose`、`/sources/{id}/analyze`、`/wiki/rewrite/(start|continue)`。原有的整理与同步路径限制不变。

### 7. 凭据边界

不改凭据存储位置、绑定方式、OAuth 流程与 scope；`chatgpt.py` 与 `chatgpt_auth.py` 未改。无人值守进程（launchd）通过现有 `Accounts` 接口取用凭据：账号目录位于 `SB_ENV_FILE` 所在目录旁的 `.secondbrain-chatgpt/`，launchd plist 已设置 `SB_ENV_FILE`，因此解析到同一位置；token 刷新沿用现有逻辑。

## 后果

- 选了套餐后，所有 LLM 调用都按套餐走，费用显示「套餐内」；额度耗尽时定时运行会失败并在 Web 提醒，用户在额度刷新后手动重跑。
- `wiki_backend` 仍可读，但 Web 设置会把它迁成 `llm.backend`。
- 首次全量运行在套餐下可能触发 `run.plan_max_calls`，需要调大或分次运行。
