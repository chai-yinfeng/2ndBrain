# 0036 — ChatGPT 套餐扩展到关联整理、CLI 材料整理与知识同步

- 状态：已接受；接线与离线测试完成，真实的多模型对照尚未运行
- 日期：2026-12-06
- 关联：ADR 0032（本 ADR 扩大其适用范围，凭据存储与隔离边界不变）、ADR 0033、ADR 0035

## 背景

ADR 0032 只让 Web 中的材料整理可以选 ChatGPT 套餐后端。CLI `sb wiki ingest`、知识同步和关联整理（全库重整与 `--batch`）仍然走 `llm_backend`（DeepSeek）。接下来要在同一个库上对比几个模型的关联整理效果，所以这几条路径也要能走套餐，提案也要能导出并离线对照。

## 决策

### 1. 适用范围

`wiki_backend: chatgpt` 时，下面这些入口里的所有知识整理调用都走 ChatGPT 套餐：

- 关联整理：`sb wiki organize`、`--batch`，以及 Web 的预览。
- CLI 材料整理：`sb wiki ingest`。
- 知识同步：`sb wiki sync --apply`、Web 同步。

一次运行里的全部调用都用同一个后端，包括检索词、相关性判定这类 cheap 调用。套餐沿用 ADR 0032 的约定：cheap 与 strong 用同一个模型，即账号设置中选定的模型。

下面这些入口不变：

- 每日 `sb run`（抓取与 L0/L1/L2）仍然用 `llm_backend`。
- `sb add --ingest`、登记已读后的整理、`papers`、`lint --llm`、`rewrite` 本次没有改动，仍然用 `llm_backend`。

Web 中走套餐的整理和同步只接受本机请求（`chatgpt_local`），这与 ADR 0032 一致。

### 2. 失败不降级

套餐调用失败时，原因直接报出来，不切换到 DeepSeek。这包括：

- 账号未连接或凭据缺失。
- 账号或模型被改动。
- 额度不足。
- 请求错误。

关联整理失败时不生成提案，CLI 以非零状态退出。

### 3. 按次指定模型

`--model` 适用于 `wiki organize`、`wiki ingest` 和 `wiki sync`：

- 指定的模型必须在当前账号已刷新的模型目录里（`Accounts.profiles()[].models`），否则报错并列出可选模型。
- 没有选套餐时使用 `--model` 也会报错。
- 不指定时，使用设置中选定的模型。

`ChatGPTBackend` 原有的核对要求模型等于设置中选定的模型。现在加了 `override` 参数：设置后，只放行当前活动账号目录中的模型。账号核对保持不变：仍然必须是当前活动账号。凭据的存储位置、绑定方式、OAuth 与 scope 都不变。

### 4. 费用口径

套餐不按 token 计价。pricing 为空，所以 `llm_calls.cost_usd` 记为 0。界面和 CLI 显示「套餐内」，同时显示调用次数和输入 / 输出 token，不估算金额。

`run.max_cost_usd` 在套餐下不起作用。关联整理预览改用资源上限 `wiki.plan_max_calls`（默认 200，每次预览的调用数）。超出上限的调用不发出，会写进提案的 `skipped`，并注明原因。这个数字只是资源边界，不是效果目标。

材料整理每份材料的调用次数是有结构上限的，所以不另设调用上限。

### 5. 截断重试

套餐后端不支持 `max_output_tokens`。截断重试和校验重试都在 DeepSeek 后端内部实现，套餐后端本来就没有，所以关联整理调大 `max_tokens` 只对 DeepSeek 生效，不会影响套餐后端。输出不合规时，按「失败不降级」直接报错。

### 6. 提案记录、导出与离线对照

- 提案记录 `backend`、`model`、`billing`、调用数与 token。
- `sb wiki organize --show ID --json PATH`，或者预览时加 `--json PATH`，可以把提案导出为独立文件（`export_version: 1`）。导出内容包括：摘要、各阶段统计、当前与预期指标、支持度、链接来源，以及完整提案。新提案覆盖旧提案之后，导出文件不受影响。
- `sb wiki organize --compare A.json --compare B.json [--json OUT]` 做离线对照，不调用模型，内容包括：
  - 主题归属的两两 Jaccard。
  - 同主题页对的两两 Jaccard，不依赖主题 slug。
  - 链接的并集与交集，复用 `compare_links`，并按来源分开统计。
  - 证据判定的差异。

## 后果

- 同一个库可以按模型各跑一次预览并导出，然后离线对照，正式工作区的页面不会被写入。
- 套餐下的成本只能看调用数和 token；跨后端对比费用时需要换算。
- 上面第 1 节列出的、仍走 `llm_backend` 的入口，以后如果也要走套餐，再单独决定。

## 补记（2026-12-06）：被 ADR 0038 部分取代

第 1 节「下面这些入口不变」整段已被 ADR 0038 取代：每日 `sb run`、`sb add --ingest`、登记已读后的整理、`papers`、`lint --llm`、`rewrite` 以及其他 LLM 路径都改为按同一个开关 `llm.backend` 选择后端。`wiki_backend: chatgpt` 保留为 `llm.backend: chatgpt` 的兼容别名。第 2–6 节（失败不降级、`--model`、费用口径、截断重试、提案导出与对照）继续有效；`sb run` 在套餐下的调用上限见 ADR 0038 的 `run.plan_max_calls`。
